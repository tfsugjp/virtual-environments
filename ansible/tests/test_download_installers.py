"""Check the privilege boundaries of the AWS and Miniconda installers."""

import unittest
from pathlib import Path


BUILD = Path(__file__).resolve().parents[2] / "images/ubuntu/scripts/build"


class DownloadInstallerBoundaries(unittest.TestCase):
    def test_aws_uses_private_staging_for_all_downloads_and_execution(self):
        script = (BUILD / "install-aws-tools.sh").read_text()
        stage = script.index('installer_stage=$(mktemp -d /opt/.aws-tools.')
        cleanup = script.index('trap \'rm -rf -- "$installer_stage"\' EXIT')
        first_download = script.index('awscliv2_archive_path=$(download_with_retry')
        self.assertLess(stage, cleanup)
        self.assertLess(cleanup, first_download)
        for line in script.splitlines():
            if '=$(download_with_retry ' in line:
                self.assertIn('"$installer_stage/', line)
        self.assertNotIn('/tmp/aws', script)
        self.assertNotIn('/tmp/install', script)
        for executable in ('"$installer_stage/cli/aws/install"', '"$installer_stage/sam/install"'):
            execute = script.index(executable)
            verify = script.rindex('check-build-toolcache.py" "$installer_stage"', 0, execute)
            self.assertLess(verify, execute)

    def test_aws_checks_existing_installations_before_updates(self):
        script = (BUILD / "install-aws-tools.sh").read_text()
        execute = script.index('"$installer_stage/cli/aws/install"')
        for prefix in ("/usr/local/aws-cli", "/usr/local/aws-sam-cli"):
            check = f'check-build-toolcache.py" {prefix}'
            self.assertLess(script.index(check), execute)
        self.assertIn('cli_update=(--update)', script)
        self.assertIn('sam_update=(--update)', script)

    def test_miniconda_validates_and_reuses_only_complete_installations(self):
        script = (BUILD / "install-miniconda.sh").read_text()
        verify = script.index('check-build-toolcache.py" "$CONDA"')
        existing = script.index('if [[ -e "$CONDA" ]]')
        stage = script.index('installer_stage=$(mktemp -d /opt/.miniconda.')
        download = script.index('curl -fsSL')
        execute = script.index('bash "$installer_stage/miniconda.sh"')
        self.assertLess(verify, existing)
        self.assertLess(existing, stage)
        self.assertLess(stage, download)
        self.assertLess(download, execute)
        self.assertIn('trap \'rm -rf -- "$installer_stage"\' EXIT', script)
        self.assertNotIn(' -o miniconda.sh', script)


if __name__ == "__main__":
    unittest.main()
