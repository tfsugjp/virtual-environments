build {
  sources = var.cloud_provider == "aws" ? ["source.amazon-ebs.image"] : ["source.azure-arm.image"]
  name    = "ubuntu-24_04"

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/env PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/bin/bash '{{ .Path }}'"
    script          = "${path.root}/../scripts/helpers/check-opt-permissions.sh"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' --provisioning-bin"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /opt/hostedtoolcache"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /usr/local/.ghcup"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /usr/local/share/vcpkg"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /usr/local/lib/android"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /opt/actionarchivecache"
    script          = "${path.root}/../scripts/helpers/check-build-toolcache.py"
  }

  provisioner "shell" {
    inline = [
      "test '${var.helper_script_folder}' = '${var.image_folder}/helpers' && test '${var.installer_script_folder}' = '${var.image_folder}/installers' && test '${var.imagedata_file}' = '${var.image_folder}/imagedata.json'",
      "test -d /opt/runner-provisioning/bin || /usr/bin/sudo /usr/bin/install -d -o root -g root -m 0755 -- /opt/runner-provisioning/bin",
      "mkdir -m 0700 -- /var/tmp/runner-image-upload",
      "mkdir -m 0755 -- /var/tmp/runner-image-upload/helpers /var/tmp/runner-image-upload/installers /var/tmp/runner-image-upload/post-gen /var/tmp/runner-image-upload/tests /var/tmp/runner-image-upload/docs-gen /var/tmp/runner-image-upload/docs-gen/software-report-base"
    ]
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/helpers"
    source      = "${path.root}/../scripts/helpers/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/installers"
    source      = "${path.root}/../scripts/build/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/post-gen"
    source      = "${path.root}/../assets/post-gen/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/tests"
    source      = "${path.root}/../scripts/tests/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/docs-gen"
    source      = "${path.root}/../scripts/docs-gen/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/docs-gen/software-report-base"
    source      = "${path.root}/../../../helpers/software-report-base/"
  }

  provisioner "file" {
    destination = "/var/tmp/runner-image-upload/installers/toolset.json"
    source      = "${path.root}/../toolsets/toolset-2404.json"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/python3 -I '{{ .Path }}' /var/tmp/runner-image-upload '${var.image_folder}'"
    script          = "${path.root}/../scripts/helpers/stage-image-generation.py"
  }

  provisioner "shell" {
    inline = ["rm -rf -- /var/tmp/runner-image-upload"]
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    script          = "${path.root}/../scripts/build/configure-apt-mock.sh"
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "DEBIAN_FRONTEND=noninteractive", "APT_SNAPSHOT_TIMESTAMP=${var.apt_snapshot_timestamp}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts = [
      "${path.root}/../scripts/build/install-ms-repos.sh",
      "${path.root}/../scripts/build/configure-apt-sources.sh",
      "${path.root}/../scripts/build/configure-apt.sh"
    ]
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    script          = "${path.root}/../scripts/build/configure-limits.sh"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    inline = [
      "mv ${var.image_folder}/docs-gen ${var.image_folder}/SoftwareReport",
      "mv ${var.image_folder}/post-gen ${var.image_folder}/post-generation"
    ]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "IMAGE_VERSION=${var.image_version}", "IMAGEDATA_FILE=${var.imagedata_file}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/configure-image-data.sh"]
  }

  provisioner "shell" {
    environment_vars = ["IMAGE_VERSION=${var.image_version}", "IMAGE_OS=${var.image_os}", "HELPER_SCRIPTS=${var.helper_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/configure-environment.sh"]
  }

  provisioner "shell" {
    environment_vars = ["DEBIAN_FRONTEND=noninteractive", "HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/install-apt-vital.sh"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/install-powershell.sh"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} pwsh -f {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/Install-PowerShellModules.ps1", "${path.root}/../scripts/build/Install-PowerShellAzModules.ps1"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}", "DEBIAN_FRONTEND=noninteractive"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts = [
      "${path.root}/../scripts/build/install-actions-cache.sh",
      "${path.root}/../scripts/build/install-apt-common.sh",
      "${path.root}/../scripts/build/install-azcopy.sh",
      "${path.root}/../scripts/build/install-azure-cli.sh",
      "${path.root}/../scripts/build/install-azure-devops-cli.sh",
      "${path.root}/../scripts/build/install-bicep.sh",
      "${path.root}/../scripts/build/install-apache.sh",
      "${path.root}/../scripts/build/install-aws-tools.sh",
      "${path.root}/../scripts/build/install-clang.sh",
      "${path.root}/../scripts/build/install-swift.sh",
      "${path.root}/../scripts/build/install-cmake.sh",
      "${path.root}/../scripts/build/install-codeql-bundle.sh",
      "${path.root}/../scripts/build/install-awf.sh",
      "${path.root}/../scripts/build/install-container-tools.sh",
      "${path.root}/../scripts/build/install-dotnetcore-sdk.sh",
      "${path.root}/../scripts/build/install-microsoft-edge.sh",
      "${path.root}/../scripts/build/install-gcc-compilers.sh",
      "${path.root}/../scripts/build/install-firefox.sh",
      "${path.root}/../scripts/build/install-gfortran.sh",
      "${path.root}/../scripts/build/install-git.sh",
      "${path.root}/../scripts/build/install-git-lfs.sh",
      "${path.root}/../scripts/build/install-github-cli.sh",
      "${path.root}/../scripts/build/install-google-chrome.sh",
      "${path.root}/../scripts/build/install-google-cloud-cli.sh",
      "${path.root}/../scripts/build/install-haskell.sh",
      "${path.root}/../scripts/build/install-java-tools.sh",
      "${path.root}/../scripts/build/install-kubernetes-tools.sh",
      "${path.root}/../scripts/build/install-miniconda.sh",
      "${path.root}/../scripts/build/install-kotlin.sh",
      "${path.root}/../scripts/build/install-mysql.sh",
      "${path.root}/../scripts/build/install-nginx.sh",
      "${path.root}/../scripts/build/install-nvm.sh",
      "${path.root}/../scripts/build/install-nodejs.sh",
      "${path.root}/../scripts/build/install-copilot-cli.sh",
      "${path.root}/../scripts/build/install-bazel.sh",
      "${path.root}/../scripts/build/install-php.sh",
      "${path.root}/../scripts/build/install-postgresql.sh",
      "${path.root}/../scripts/build/install-pulumi.sh",
      "${path.root}/../scripts/build/install-ruby.sh",
      "${path.root}/../scripts/build/install-rust.sh",
      "${path.root}/../scripts/build/install-julia.sh",
      "${path.root}/../scripts/build/install-selenium.sh",
      "${path.root}/../scripts/build/install-packer.sh",
      "${path.root}/../scripts/build/install-vcpkg.sh",
      "${path.root}/../scripts/build/configure-dpkg.sh",
      "${path.root}/../scripts/build/install-yq.sh",
      "${path.root}/../scripts/build/install-android-sdk.sh",
      "${path.root}/../scripts/build/install-pypy.sh",
      "${path.root}/../scripts/build/install-python.sh",
      "${path.root}/../scripts/build/install-zstd.sh",
      "${path.root}/../scripts/build/install-ninja.sh"
    ]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/install-docker.sh"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} pwsh -f {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/Install-Toolset.ps1", "${path.root}/../scripts/build/Configure-Toolset.ps1"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/install-pipx-packages.sh"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}", "DEBIAN_FRONTEND=noninteractive", "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}"]
    execute_command  = "/bin/sh -c '{{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/install-homebrew.sh"]
  }

  provisioner "shell" {
    environment_vars = ["HELPER_SCRIPTS=${var.helper_script_folder}"]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/configure-snap.sh"]
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    script          = "${path.root}/../scripts/build/list-dpkg.sh"
  }

  provisioner "shell" {
    execute_command   = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    expect_disconnect = true
    inline            = ["echo 'Reboot VM'", "sudo reboot"]
  }

  provisioner "shell" {
    execute_command     = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    pause_before        = "5m0s"
    scripts             = ["${path.root}/../scripts/build/cleanup.sh"]
    start_retry_timeout = "10m"
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    inline = [
      "test -n \"$SUDO_USER\"",
      "test ! -e \"${var.image_folder}/software-report.md\" && test ! -L \"${var.image_folder}/software-report.md\"",
      "test ! -e \"${var.image_folder}/software-report.json\" && test ! -L \"${var.image_folder}/software-report.json\"",
      "install -o \"$SUDO_USER\" -g root -m 0644 /dev/null \"${var.image_folder}/software-report.md\"",
      "install -o \"$SUDO_USER\" -g root -m 0644 /dev/null \"${var.image_folder}/software-report.json\""
    ]
  }

  provisioner "shell" {
    environment_vars = [
      "PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin",
      "AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache",
      "RUNNER_TOOL_CACHE=/opt/hostedtoolcache",
      "ANDROID_SDK_ROOT=/usr/local/lib/android/sdk",
      "ANDROID_HOME=/usr/local/lib/android/sdk",
      "VCPKG_ROOT=/usr/local/share/vcpkg",
      "VCPKG_INSTALLATION_ROOT=/usr/local/share/vcpkg",
      "GIT_CONFIG_COUNT=1",
      "GIT_CONFIG_KEY_0=safe.directory",
      "GIT_CONFIG_VALUE_0=/usr/local/share/vcpkg",
      "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE=/opt/actionarchivecache",
      "IMAGE_VERSION=${var.image_version}",
      "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}",
    ]
    inline = [
      "unset ANDROID_NDK ANDROID_NDK_HOME ANDROID_NDK_ROOT ANDROID_NDK_LATEST_HOME",
      "if [ -d /usr/local/lib/android/sdk ]; then",
      "  ndk=$(/usr/bin/sed -nE 's#^ANDROID_NDK=\"?(/usr/local/lib/android/sdk|/opt/runner-android-sdk/[0-9a-f]{64})/ndk/([0-9]+([.][0-9]+)*)\"?$#\\2#p' /etc/environment)",
      "  latest=$(/usr/bin/sed -nE 's#^ANDROID_NDK_LATEST_HOME=\"?(/usr/local/lib/android/sdk|/opt/runner-android-sdk/[0-9a-f]{64})/ndk/([0-9]+([.][0-9]+)*)\"?$#\\2#p' /etc/environment)",
      "  case \"$ndk:$latest\" in *[!0-9.:]*|:*|*:) exit 1;; esac",
      "  test -d \"/usr/local/lib/android/sdk/ndk/$ndk\" && test -d \"/usr/local/lib/android/sdk/ndk/$latest\" || exit 1",
      "  export ANDROID_NDK=\"/usr/local/lib/android/sdk/ndk/$ndk\" ANDROID_NDK_HOME=\"/usr/local/lib/android/sdk/ndk/$ndk\" ANDROID_NDK_ROOT=\"/usr/local/lib/android/sdk/ndk/$ndk\" ANDROID_NDK_LATEST_HOME=\"/usr/local/lib/android/sdk/ndk/$latest\"",
      "fi",
      "pwsh -File ${var.image_folder}/SoftwareReport/Generate-SoftwareReport.ps1 -OutputDirectory ${var.image_folder}",
      "pwsh -File ${var.image_folder}/tests/RunAll-Tests.ps1 -OutputDirectory ${var.image_folder}",
    ]
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    inline = [
      "install -o root -g root -m 0644 \"${var.image_folder}/software-report.md\" \"${var.image_folder}/.software-report.md.new\"",
      "mv -T -- \"${var.image_folder}/.software-report.md.new\" \"${var.image_folder}/software-report.md\"",
      "install -o root -g root -m 0644 \"${var.image_folder}/software-report.json\" \"${var.image_folder}/.software-report.json.new\"",
      "mv -T -- \"${var.image_folder}/.software-report.json.new\" \"${var.image_folder}/software-report.json\""
    ]
  }

  provisioner "file" {
    destination = "${path.root}/../Ubuntu2404-Readme.md"
    direction   = "download"
    source      = "${var.image_folder}/software-report.md"
  }

  provisioner "file" {
    destination = "${path.root}/../software-report.json"
    direction   = "download"
    source      = "${var.image_folder}/software-report.json"
  }

  provisioner "shell" {
    environment_vars = [
      "PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin",
      "AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache",
      "RUNNER_TOOL_CACHE=/opt/hostedtoolcache",
      "ANDROID_SDK_ROOT=/usr/local/lib/android/sdk",
      "ANDROID_HOME=/usr/local/lib/android/sdk",
      "VCPKG_ROOT=/usr/local/share/vcpkg",
      "VCPKG_INSTALLATION_ROOT=/usr/local/share/vcpkg",
      "GIT_CONFIG_COUNT=1",
      "GIT_CONFIG_KEY_0=safe.directory",
      "GIT_CONFIG_VALUE_0=/usr/local/share/vcpkg",
      "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE=/opt/actionarchivecache",
      "HELPER_SCRIPT_FOLDER=${var.helper_script_folder}",
      "INSTALLER_SCRIPT_FOLDER=${var.installer_script_folder}",
      "IMAGE_FOLDER=${var.image_folder}",
    ]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/configure-system.sh"]
  }

  provisioner "shell" {
    environment_vars = [
      "PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin",
      "AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache",
      "RUNNER_TOOL_CACHE=/opt/hostedtoolcache",
      "ANDROID_SDK_ROOT=/usr/local/lib/android/sdk",
      "ANDROID_HOME=/usr/local/lib/android/sdk",
      "VCPKG_ROOT=/usr/local/share/vcpkg",
      "VCPKG_INSTALLATION_ROOT=/usr/local/share/vcpkg",
      "GIT_CONFIG_COUNT=1",
      "GIT_CONFIG_KEY_0=safe.directory",
      "GIT_CONFIG_VALUE_0=/usr/local/share/vcpkg",
      "ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE=/opt/actionarchivecache",
      "HELPER_SCRIPTS=${var.helper_script_folder}",
    ]
    execute_command  = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    scripts          = ["${path.root}/../scripts/build/post-build-validation.sh"]
  }

  provisioner "shell" {
    execute_command = "/usr/bin/sudo /usr/bin/sh -c 'export IMAGE_BUILD_PROVISIONING_PATH=true PATH=/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache; {{ .Vars }} {{ .Path }}'"
    inline          = ["sleep 30", "if [ -x /usr/sbin/waagent ] && [ -f /etc/waagent.conf ]; then /usr/sbin/waagent -force -deprovision+user; fi && export HISTSIZE=0 && sync"]
  }

}
