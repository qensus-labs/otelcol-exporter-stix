FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /opt/taxii2

# Install curl to fetch the test data
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt-get/lists/*


COPY src /opt/taxii2

# Install Medallion and pull the official test data
# RUN pip install --no-cache-dir medallion

# setuptools removed pkg_resources in v82: https://github.com/pypa/setuptools/compare/v81.0.0...v82.0.0
RUN pip install --upgrade pip \
    && pip install setuptools==81.0.0 \
    && pip install .

EXPOSE 5000

# 1. Load data into the memory config, 2. Start the server on all interfaces
CMD ["medallion", "--host", "0.0.0.0", "--port", "5000", "--log-level=DEBUG",  "--debug-mode", "/opt/taxii2/config.json"]
