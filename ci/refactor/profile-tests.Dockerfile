# Test-only image based on the 1.3.2 staff API runtime. The platform publishes
# partner API and worker packages in separate images; copy them in so one test
# process can verify the settings prefix used by each service.
FROM openg2p/openg2p-registry-celery:1.3.2 AS celery
FROM openg2p/openg2p-registry-partner-api:1.3.2 AS partner
FROM openg2p/openg2p-registry-staff-api:1.3.2
RUN pip install --no-cache-dir pytest==8.4.2 PyYAML==6.0.2
RUN pip install --no-cache-dir celery==5.6.3 xmltodict==1.0.4 openpyxl==3.1.5
COPY --from=celery /usr/local/lib/python3.12/site-packages/openg2p_registry_celery_worker /usr/local/lib/python3.12/site-packages/openg2p_registry_celery_worker
COPY --from=partner /usr/local/lib/python3.12/site-packages/openg2p_registry_partner_api /usr/local/lib/python3.12/site-packages/openg2p_registry_partner_api
