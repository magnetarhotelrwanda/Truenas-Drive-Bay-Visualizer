FROM python:3.11-slim

# sas3ircu is Broadcom proprietary and not apt-installable — it's bind-mounted
# in from the TrueNAS host (see README). It handles both drive data AND the
# locate/LED function directly via LSI firmware ioctl, so no other SCSI/SES
# tooling is needed in this image.
#
# openssl generates/inspects the self-signed TLS cert.
# smartmontools (smartctl) reads drive health data (power-on hours, data
# written, overall health) shown in the drive detail modal.
RUN apt-get update && \
    apt-get install -y --no-install-recommends openssl smartmontools && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8080
CMD ["python", "app.py"]
