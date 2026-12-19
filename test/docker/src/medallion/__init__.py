import hmac
import importlib
import logging
import warnings

from flask import Response, current_app, json
from flask_httpauth import HTTPBasicAuth, HTTPTokenAuth, MultiAuth

from .backends import base as mbe_base
from .common import APPLICATION_INSTANCE
from .exceptions import BackendError, InitializationError, ProcessingError
from .version import __version__  # noqa
from .views import MEDIA_TYPE_TAXII_V21


# Console Handler for medallion messages
ch = logging.StreamHandler()
ch.setFormatter(
    logging.Formatter(
        "[%(name)s] [%(levelname)-8s] [%(asctime)s] %(message)s"
    )
)

log = logging.getLogger(__name__)
if not log.handlers:
    log.addHandler(ch)


# Individual authentication mechanisms
basic_auth = HTTPBasicAuth()
bearer_auth = HTTPTokenAuth(scheme="Bearer")
api_key_auth = HTTPTokenAuth(
    scheme="ApiKey",
    header="X-API-Key",
)

# Public authentication interface. Existing @auth.login_required
# decorators can continue to use this object.
auth = MultiAuth(basic_auth, bearer_auth, api_key_auth)


def get_user_credentials(username):
    """Return normalized credentials for a configured user.

    Supports both legacy:
        {"admin": "password"}

    And structured:
        {"admin": {"password": "...", "bearer_token": "...",
                   "api_key": "..."}}
    """
    users = current_app.users_config
    credentials = users.get(username)

    if isinstance(credentials, str):
        # Backward compatibility with the legacy configuration.
        return {"password": credentials}

    if isinstance(credentials, dict):
        return credentials

    return {}


@basic_auth.get_password
def get_pwd(username):
    """Return the configured password for HTTP Basic authentication."""
    return get_user_credentials(username).get("password")


def find_user_by_token(token, credential_name):
    """Find a user matching a bearer token or API key.

    Returns the username on success, or None on failure.
    """
    if not isinstance(token, str) or not token:
        return None

    for username, configured in current_app.users_config.items():
        if isinstance(configured, str):
            # Legacy entries contain passwords only.
            continue

        if not isinstance(configured, dict):
            continue

        expected = configured.get(credential_name)

        if (
            isinstance(expected, str)
            and expected
            and hmac.compare_digest(token, expected)
        ):
            return username

    return None


@bearer_auth.verify_token
def verify_bearer_token(token):
    """Validate Authorization: Bearer <token>."""
    return find_user_by_token(token, "bearer_token")


@api_key_auth.verify_token
def verify_api_key(token):
    """Validate X-API-Key: <api-key>."""
    return find_user_by_token(token, "api_key")


def set_config(flask_application_instance, prop_name, config):
    log.debug(
        "Registering medallion %s configuration into %s",
        prop_name,
        flask_application_instance,
    )

    if prop_name == "taxii":
        flask_application_instance.taxii_config = config.get(
            "taxii", {"max_page_size": 100}
        )
        flask_application_instance.taxii_config.setdefault(
            "interop_requirements", False
        )

    elif prop_name == "users":
        users = config.get("users")

        if users is None:
            log.warning(
                "No user information provided; using the default user."
            )
            users = {"user": "pass"}

        if not isinstance(users, dict):
            raise InitializationError(
                "The users configuration must be a dictionary.", 400
            )

        for username, credentials in users.items():
            if not isinstance(username, str) or not username:
                raise InitializationError(
                    "Usernames must be non-empty strings.", 400
                )

            if isinstance(credentials, str):
                # Legacy password-only configuration.
                continue

            if not isinstance(credentials, dict):
                raise InitializationError(
                    "Credentials for user {!r} must be a string or "
                    "a dictionary.".format(username),
                    400,
                )

            allowed = {"password", "bearer_token", "api_key"}
            unknown = set(credentials) - allowed

            if unknown:
                raise InitializationError(
                    "Unsupported credential types for user {!r}: {}"
                    .format(username, ", ".join(sorted(unknown))),
                    400,
                )

            for key, value in credentials.items():
                if not isinstance(value, str) or not value:
                    raise InitializationError(
                        "Credential {!r} for user {!r} must be a "
                        "non-empty string.".format(key, username),
                        400,
                    )

        flask_application_instance.users_config = users

    elif prop_name == "backend":
        if "backend" in config:
            flask_application_instance.backend_config = config["backend"]
        else:
            raise InitializationError(
                "You did not give backend information in your config.",
                408,
            )

def connect_to_backend(config_info, clear_db=False):
    log.debug("Initializing backend configuration using: {}".format(config_info))

    try:
        backend_cls_name = config_info["module_class"]
    except KeyError:
        raise ValueError("No module_class parameter provided for the TAXII server.")

    try:
        backend_mod_name = config_info["module"]
    except KeyError:
        # Handle configurations which only specify a backend class name
        try:
            backend_cls = mbe_base.BackendRegistry.get(backend_cls_name)
        except KeyError as exc:
            msg = "Unknown backend {!r}".format(backend_cls_name)
            log.error(msg)
            raise ValueError(msg) from exc
    else:
        # Handle configurations which specify a module to load
        warnings.warn(
            "Backend module paths in configuration will be removed in future. "
            "Simply use the backend class name in 'module_class' or add a "
            "medallion.backends entrypoint for more exotic implementations.",
            DeprecationWarning
        )
        try:
            backend_mod = importlib.import_module(backend_mod_name)
            backend_cls = getattr(backend_mod, backend_cls_name)
        except (ImportError, AttributeError) as exc:
            log.error(
                "Failed to load backend %r from %r",
                backend_cls_name, backend_mod_name,
            )
            raise exc
        else:
            log.debug(
                "Instantiating medallion backend with %r from %r",
                backend_cls_name, backend_mod_name,
            )

    # Finally, instantiate the backend class with the configuration passed in
    try:
        config_info["clear_db"] = clear_db
        return backend_cls(**config_info)
    except BaseException as exc:
        log.error("Failed to instantiate %r: %s", backend_cls_name, exc)
        raise exc


def register_blueprints(flask_application_instance):
    from medallion.views import collections, discovery, manifest, objects

    with flask_application_instance.app_context():
        log.debug("Registering medallion blueprints into {}".format(current_app))
        current_app.register_blueprint(collections.collections_bp)
        current_app.register_blueprint(discovery.discovery_bp)
        current_app.register_blueprint(manifest.manifest_bp)
        current_app.register_blueprint(objects.objects_bp)

@basic_auth.get_password
def get_pwd(username):
    return get_user_credentials(username).get("password")

@bearer_auth.verify_token
def verify_bearer_token(token):
    return find_user_by_token(token, "bearer_token")

@api_key_auth.verify_token
def verify_api_key(token):
    return find_user_by_token(token, "api_key")


@APPLICATION_INSTANCE.errorhandler(500)
def handle_error(error):
    e = {
        "title": "InternalError",
        "http_status": "500",
        "description": str(error),
    }
    return Response(
        response=json.dumps(e),
        status=500,
        mimetype=MEDIA_TYPE_TAXII_V21,
    )


@APPLICATION_INSTANCE.errorhandler(ProcessingError)
def handle_processing_error(error):
    e = {
        "title": str(error.__class__.__name__),
        "http_status": str(error.status),
        "description": str(error),
    }
    return Response(
        response=json.dumps(e),
        status=error.status,
        headers=getattr(error, "headers", None),
        mimetype=MEDIA_TYPE_TAXII_V21,
    )


@APPLICATION_INSTANCE.errorhandler(BackendError)
def handle_backend_error(error):
    e = {
        "title": str(error.__class__.__name__),
        "http_status": str(error.status),
        "description": str(error),
    }
    return Response(
        response=json.dumps(e),
        status=error.status,
        mimetype=MEDIA_TYPE_TAXII_V21,
    )
