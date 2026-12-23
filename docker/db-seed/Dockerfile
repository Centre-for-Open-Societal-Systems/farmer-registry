# The registry platform's db-seed image with the Farmer extension's seed, as
# OpenG2P's registry repositories build theirs. The platform image brings the
# entrypoint and the generic machinery (upload_templates.py,
# create_sample_staff_users.py); this image adds the extension's metadata, approval
# policy, templates and reporting views, and the Farmer sample loader (run only
# with LOAD_SAMPLE_DATA=true: on every New Dev deploy (ci/deploy/deployment.py) and on staging only
# when the staging build's LOAD_SAMPLE_DATA option is on).
# Build from the repository root:  docker build -f docker/db-seed/Dockerfile .
ARG BASE_IMAGE_VERSION=1.3.2
FROM openg2p/openg2p-registry-db-seed:${BASE_IMAGE_VERSION}

# The platform image ships the reference registry's seed; only Farmer's is applied.
RUN rm -rf /seed/meta_data/* /seed/awe_meta_data/* /seed/templates/* /seed/seed-data/*

# The platform runs SQL in path order. The AWE directory holds the approval policy and
# the callback secret template, which the platform handles separately.
# The platform loads the policies only with sample data unless this is set, and
# the chart has no value for it: without it a fresh install has no policy.
ENV LOAD_AWE_POLICIES=true
COPY farmer-extension/src/openg2p_registry_farmer_extension/meta_data/     /seed/meta_data/
COPY farmer-extension/src/openg2p_registry_farmer_extension/awe_meta_data/ /seed/awe_meta_data/

# Templates are uploaded on every seed run under their file names.
COPY farmer-extension/src/openg2p_registry_farmer_extension/templates/ /seed/templates/

COPY docker/db-seed/sync_geo_levels.py /seed/oan-reporting/sync_geo_levels.py
COPY docker/db-seed/reporting_views.sql /seed/reporting_views.sql

# Sample data (LOAD_SAMPLE_DATA=true). The platform image checks out openg2p-data
# at /openg2p-data; this one checks out the OAN copy at a pinned commit in its place:
# the ETH-OAN pack's farm facts (samples/farms.json), the sample profile photos
# (samples/photos/<individual_id>.webp) and the OAN theme. The sample
# people come from Master Data's API. ab99646 is the merge commit of openg2p-data
# PR #115 on develop (the OAN logo and tab icon); it includes the Gen1 geography of
# #97 and the Gen1 codes of #94, the pack Master Data is seeded from, so the sample
# people's places are known.
ARG OPENG2P_DATA_REPO=https://github.com/Centre-for-Open-Societal-Systems/openg2p-data.git
ARG OPENG2P_DATA_REF=ab996468353f68b8488f5b1483bf551fb1206ed4
RUN rm -rf /openg2p-data && mkdir -p /openg2p-data && cd /openg2p-data \
    && git init -q && git remote add origin ${OPENG2P_DATA_REPO} \
    && git fetch -q --depth 1 origin ${OPENG2P_DATA_REF} && git checkout -q FETCH_HEAD \
    && rm -rf .git

# mds_client.py is the registry platform's Master Data client
# (OpenG2P/registry-platform docker/db-seed/mds_client.py at e7e6e269), unchanged.
# The 1.3.2 image ships the same file as /seed/mds_client.py; this copy is what
# the repository's loader tests import.
COPY --chmod=755 docker/db-seed/mds_client.py /seed/
COPY --chmod=755 docker/db-seed/load_sample_data.py /seed/

# OAN theme: the staff-portal theme (palette, background image, logo) is data in
# openg2p-data (themes/oan_theme), checked out above at the one pinned commit.
# Render this registry's entry into the seed tree; it sorts after the registry
# configuration and points it at the oan_theme row.
RUN mkdir -p /seed/meta_data/registry-configurations  && cd /openg2p-data  && python3 scripts/themes/build_theme_sql.py farmer > /seed/meta_data/registry-configurations/zz_oan_theme.sql
