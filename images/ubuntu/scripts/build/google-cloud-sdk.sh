#!/bin/bash -e
################################################################################
##  File:  google-cloud-sdk.sh
##  Desc:  Install the Google Cloud SDK
################################################################################

exec /usr/bin/bash "${BASH_SOURCE[0]%/*}/install-google-cloud-cli.sh" "$@"
