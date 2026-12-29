ARG BUILD_FROM=python:3.12-slim
FROM ${BUILD_FROM}

RUN apt-get update && apt-get install -y --no-install-recommends \
      jq \
      curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py room_config.py qr_svg.py phone_auth.py direct_control.py direct_now.py firetv_direct.py uc_firetv_integration.py live_activity.py index.html edit.html wizard.html run.sh ./
COPY drivers ./drivers
COPY sky_app_icons ./sky_app_icons
RUN chmod +x run.sh

ENV PYTHONUNBUFFERED=1
ENV DATA_DIR=/data
CMD [ "/app/run.sh" ]
