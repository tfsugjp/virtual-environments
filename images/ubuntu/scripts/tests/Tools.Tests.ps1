Import-Module "$PSScriptRoot/../helpers/Common.Helpers.psm1"
Describe "azcopy" {
    It "azcopy" {
        "azcopy --version" | Should -ReturnZeroExitCode
    }

    It "azcopy10 link exists" {
        "azcopy10 --version" | Should -ReturnZeroExitCode
    }
}

Describe "Bicep" -Skip:(Test-IsArm64) {
    It "Bicep" {
        "bicep --version" | Should -ReturnZeroExitCode
    }
}

Describe "Rust" {
    BeforeAll {
        $previousPath = $env:PATH
        $previousRustupHome = $env:RUSTUP_HOME
        $previousCargoHome = $env:CARGO_HOME
        $env:PATH = "/opt/runner-provisioning/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        $env:RUSTUP_HOME = "/opt/runner-provisioning/rustup"
        $env:CARGO_HOME = "/opt/runner-provisioning/cargo"
    }

    AfterAll {
        $env:PATH = $previousPath
        $env:RUSTUP_HOME = $previousRustupHome
        $env:CARGO_HOME = $previousCargoHome
    }

    It "Rustup is installed" {
        "rustup --version" | Should -ReturnZeroExitCode
    }

    It "Rustc is installed" {
        "rustc --version" | Should -ReturnZeroExitCode
    }

    It "Rustdoc is installed" {
        "rustdoc --version" | Should -ReturnZeroExitCode
    }

    It "Rustfmt is installed" {
        "rustfmt --version" | Should -ReturnZeroExitCode
    }
    
    It "cargo" {
        "cargo --version" | Should -ReturnZeroExitCode
    }

    Context "Cargo dependencies" -Skip:((-not (Test-IsUbuntu22))) {
        It "bindgen" {
            "bindgen --version" | Should -ReturnZeroExitCode
        }

        It "cbindgen" {
            "cbindgen --version" | Should -ReturnZeroExitCode
        }

        It "cargo-clippy" {
            "cargo-clippy --version" | Should -ReturnZeroExitCode
        }

        It "Cargo audit" {
            "cargo audit --version" | Should -ReturnZeroExitCode
        }

        It "Cargo outdated" {
            "cargo outdated --version" | Should -ReturnZeroExitCode
        }
    }
}

Describe "Docker" {
    It "docker client" {
        $version=(Get-ToolsetContent).docker.components | Where-Object { $_.package -eq 'docker-ce-cli' } | Select-Object -ExpandProperty version
        If ($version -ne "latest") {
            $(sudo /usr/bin/docker version --format '{{.Client.Version}}') | Should -BeLike "*$version*"
        }else{
            "sudo /usr/bin/docker version --format '{{.Client.Version}}'" | Should -ReturnZeroExitCode
        }
    }

    It "docker server" {
        $version=(Get-ToolsetContent).docker.components | Where-Object { $_.package -eq 'docker-ce' } | Select-Object -ExpandProperty version
        If ($version -ne "latest") {
            $(sudo /usr/bin/docker version --format '{{.Server.Version}}') | Should -BeLike "*$version*"
        }else{
            "sudo /usr/bin/docker version --format '{{.Server.Version}}'" | Should -ReturnZeroExitCode
        }
    }

    It "docker client/server versions match" {
        $clientVersion = $(sudo /usr/bin/docker version --format '{{.Client.Version}}')
        $serverVersion = $(sudo /usr/bin/docker version --format '{{.Server.Version}}')
        $clientVersion | Should -Be $serverVersion
    }

    It "docker buildx" {
        $version=(Get-ToolsetContent).docker.plugins | Where-Object { $_.plugin -eq 'buildx' } | Select-Object -ExpandProperty version
        If ($version -ne "latest") {
            $(docker buildx version) | Should -BeLike "*$version*"
        }else{
            "docker buildx" | Should -ReturnZeroExitCode
        }
    }

    It "docker compose" {
        $version=(Get-ToolsetContent).docker.plugins | Where-Object { $_.plugin -eq 'compose' } | Select-Object -ExpandProperty version
        If ($version -ne "latest") {
            $(docker compose version --short) | Should -BeLike "*$version*"
        }else{
            "docker compose version --short" | Should -ReturnZeroExitCode
        }
    }

    It "docker-credential-ecr-login" {
        "docker-credential-ecr-login -v" | Should -ReturnZeroExitCode
    }
}

Describe "Ansible" {
    It "Ansible" {
        "ansible --version" | Should -ReturnZeroExitCode
    }
}

Describe "Bazel" {
    It "<ToolName>" -TestCases @(
        @{ ToolName = "bazel" }
        @{ ToolName = "bazelisk" }
    ) {
        "$ToolName --version"| Should -ReturnZeroExitCode
    }
}

Describe "clang" {
    $testCases = (Get-ToolsetContent).clang.Versions | ForEach-Object { @{ClangVersion = $_} }

    It "clang <ClangVersion>" -TestCases $testCases {
        "clang-$ClangVersion --version" | Should -ReturnZeroExitCode
        "clang++-$ClangVersion --version" | Should -ReturnZeroExitCode
        "clang-format-$ClangVersion --version" | Should -ReturnZeroExitCode
        "clang-tidy-$ClangVersion --version" | Should -ReturnZeroExitCode
        "run-clang-tidy-$ClangVersion --help" | Should -ReturnZeroExitCode
    }
}

Describe "Cmake" {
    It "cmake" {
        "cmake --version" | Should -ReturnZeroExitCode
    }
}

Describe "gcc" {
    $testCases = (Get-ToolsetContent).gcc.Versions | ForEach-Object { @{GccVersion = $_} }

    It "gcc <GccVersion>" -TestCases $testCases {
        "$GccVersion --version" | Should -ReturnZeroExitCode
    }
}

Describe "gfortran" {
    $testCases = (Get-ToolsetContent).gfortran.Versions | ForEach-Object { @{GfortranVersion = $_} }

    It "gfortran <GfortranVersion>" -TestCases $testCases {
        "$GfortranVersion --version" | Should -ReturnZeroExitCode
    }
}

Describe "Mono" -Skip:((-not (Test-IsUbuntu22))) {
    It "mono" {
        "mono --version" | Should -ReturnZeroExitCode
    }

    It "msbuild" {
        "msbuild -version" | Should -ReturnZeroExitCode
    }

    It "nuget" {
        "nuget" | Should -ReturnZeroExitCode
    }
}

Describe "MSSQLCommandLineTools" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "sqlcmd" {
        "sqlcmd -?" | Should -ReturnZeroExitCode
    }
}

Describe "SqlPackage" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "sqlpackage" {
        "sqlpackage /version" | Should -ReturnZeroExitCode
    }
}

Describe "R" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "r" {
        "R --version" | Should -ReturnZeroExitCode
    }
}

Describe "Sbt" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "sbt" {
        "sbt --version" | Should -ReturnZeroExitCode
    }
}

Describe "Selenium" {
    It "Selenium is installed" {
        $seleniumPath = "/opt/runner-provisioning/bin/selenium-server.jar"
        $seleniumPath | Should -Exist
    }
}

Describe "Terraform" -Skip:((-not (Test-IsUbuntu22))) {
    It "terraform" {
        "terraform --version" | Should -ReturnZeroExitCode
    }
}

Describe "Zstd" {
    It "zstd" {
        "zstd --version" | Should -ReturnZeroExitCode
    }

    It "pzstd" {
        "pzstd --version" | Should -ReturnZeroExitCode
    }
}

Describe "Vcpkg" {
    It "vcpkg" {
        "vcpkg version" | Should -ReturnZeroExitCode
    }
}

Describe "Git" {
    It "git" {
        "git --version" | Should -ReturnZeroExitCode
    }

    # https://github.com/actions/runner-images/issues/14583
    It "git comes from the git-core PPA" {
        $(dpkg-query -W -f '${Version}' git) | Should -BeLike "*ppa*"
    }

    It "git-ftp" {
        "git-ftp --version" | Should -ReturnZeroExitCode
    }
}

Describe "Git-lfs" {
    It "git-lfs" {
        "git-lfs --version" | Should -ReturnZeroExitCode
    }
}

Describe "Heroku" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "heroku" {
        "heroku --version" | Should -ReturnZeroExitCode
    }
}

Describe "Homebrew" -Skip:($env:LIVE_HOST_PROVISIONING -eq 'true') {
    It "homebrew" {
        "/home/linuxbrew/.linuxbrew/bin/brew --version" | Should -ReturnZeroExitCode
    }
}

Describe "Julia" -Skip:(-not ((Test-IsUbuntu22-X64) -or (Test-IsUbuntu24-X64))) {
    It "julia" {
        "julia --version" | Should -ReturnZeroExitCode
    }
}

Describe "Kubernetes tools" {
    It "kind" {
        "kind version" | Should -ReturnZeroExitCode
    }

    It "kubectl" {
        "kubectl version --client=true" | Should -OutputTextMatchingRegex "Client Version: v"
    }

    It "helm" {
        "helm version --short" | Should -ReturnZeroExitCode
    }

    It "minikube" {
        "minikube version --short" | Should -ReturnZeroExitCode
    }

    It "kustomize" {
        "kustomize version" | Should -ReturnZeroExitCode
    }
}

Describe "Leiningen" -Skip:((-not (Test-IsUbuntu22-X64))) {
    It "leiningen" {
        "lein --version" | Should -ReturnZeroExitCode
    }
}

Describe "Conda" -Skip:(-not ((Test-IsUbuntu22-X64) -or (Test-IsUbuntu24-X64))) {
    It "conda" {
        "conda --version" | Should -ReturnZeroExitCode
    }
}

Describe "Packer" {
    It "packer" {
        "packer --version" | Should -ReturnZeroExitCode
    }
}

Describe "Pulumi" -Skip:(Test-IsUbuntu26) {
    It "pulumi" {
        "pulumi version" | Should -ReturnZeroExitCode
    }
}

Describe "Containers" {
    $testCases = @("podman", "buildah", "skopeo") | ForEach-Object { @{ContainerCommand = $_} }

    It "<ContainerCommand>" -TestCases $testCases {
        "$ContainerCommand -v" | Should -ReturnZeroExitCode
    }

    # https://github.com/actions/runner-images/issues/7753
    It "podman networking" {
        if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
            # Live hosts may have networks in use. Inspect them without creating one.
            & podman network ls
            $LASTEXITCODE | Should -Be 0
            return
        }

        $networkToken = [guid]::NewGuid().ToString('N')
        $networkName = "runner-test-$networkToken"
        $created = $false
        try {
            & podman network create --driver bridge --label "runner-validation=$networkToken" $networkName
            if ($LASTEXITCODE -ne 0) { throw 'Could not create the test network.' }
            $created = $true
            & podman network ls
            $LASTEXITCODE | Should -Be 0
        } finally {
            if ($created) {
                $inspection = & podman network inspect $networkName
                if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the test network for cleanup.' }
                $networks = @(($inspection -join "`n") | ConvertFrom-Json -ErrorAction Stop)
                if ($networks.Count -ne 1 -or $networks[0].name -ne $networkName -or
                    $networks[0].labels.'runner-validation' -ne $networkToken) {
                    throw 'Test network ownership could not be verified; leaving it untouched.'
                }
                & podman network rm $networkName
                if ($LASTEXITCODE -ne 0) { throw 'Could not remove the test network.' }
            }
        }
    }

    # https://github.com/actions/runner-images/issues/15182
    It "pasta AppArmor profile lets podman stop pasta" -Skip:(-not (Test-IsUbuntu26)) {
        "grep -q 'peer=podman' /etc/apparmor.d/usr.bin.pasta" | Should -ReturnZeroExitCode
    }

    # https://github.com/actions/runner-images/issues/14611
    It "podman is installed from the Ubuntu package" {
        (Get-Command podman).Source | Should -Be "/usr/bin/podman"
        "dpkg-query --show podman" | Should -ReturnZeroExitCode
    }

    # https://github.com/actions/runner-images/issues/14406
    # registries.conf must be valid v2 format; a v1 file is rejected by newer podman.
    It "podman registries.conf" {
        "podman info" | Should -ReturnZeroExitCode
        "podman info" | Should -OutputTextMatchingRegex "docker.io"
        "podman info" | Should -OutputTextMatchingRegex "quay.io"
    }

    # https://github.com/actions/runner-images/issues/14477
    It "<Directory> is owned by root" -TestCases @(
        @{ Directory = "/usr" }
        @{ Directory = "/etc" }
        @{ Directory = "/usr/local" }
        @{ Directory = "/usr/local/bin" }
    ) {
        $(stat -c "%U" $Directory) | Should -Be "root"
    }

    # https://github.com/actions/runner-images/issues/14516
    It "fusermount3 resolves to the setuid distro helper, not the podman bundle shadow" -Skip:(Test-IsUbuntu26) {
        (Get-Command fusermount3).Source | Should -Be "/usr/bin/fusermount3"
    }

}

Describe "nvm" {
    It "nvm" {
        & /usr/bin/env -i 'PATH=/usr/sbin:/usr/bin:/sbin:/bin' 'NVM_DIR=/opt/runner-provisioning/nvm' `
            /bin/bash --noprofile --norc -c '. "$NVM_DIR/nvm.sh" && nvm --version'
        $LASTEXITCODE | Should -Be 0
    }
}

Describe "Python" {
    $testCases = @("python", "pip", "python3", "pip3") | ForEach-Object { @{PythonCommand = $_} }

    It "<PythonCommand>" -TestCases $testCases {
        "$PythonCommand --version" | Should -ReturnZeroExitCode
    }
}

Describe "Ruby" {
    $testCases = @("ruby", "gem") | ForEach-Object { @{RubyCommand = $_} }

    It "<RubyCommand>" -TestCases $testCases {
        "$RubyCommand --version" | Should -ReturnZeroExitCode
    }

    $gemTestCases = (Get-ToolsetContent).rubygems | ForEach-Object { @{gemName = $_.name} }

    if ($gemTestCases) {
        It "Gem <gemName> is installed" -TestCases $gemTestCases {
            "gem list -i '^$gemName$'" | Should -OutputTextMatchingRegex "true"
        }
    }
}

Describe "yq" {
    It "yq" {
        "yq -V" | Should -ReturnZeroExitCode
    }
}

Describe "Kotlin" {
    It "kapt" {
        "kapt -version" | Should -ReturnZeroExitCode
    }

    It "kotlin" {
        "kotlin -version" | Should -ReturnZeroExitCode
    }

    It "kotlinc" {
        "kotlinc -version" | Should -ReturnZeroExitCode
    }

    It "kotlinc-jvm" {
        "kotlinc-jvm -version" | Should -ReturnZeroExitCode
    }

    It "kotlinc-js" {
        "kotlinc-js -help" | Should -ReturnZeroExitCode
    }
}

Describe "Ninja" {
    It "Make a simple ninja project" {
        $projectPath = Join-Path ([System.IO.Path]::GetTempPath()) ("ninjaproject-" + [guid]::NewGuid().ToString('N'))
        $created = $false
        try {
            New-Item -Path $projectPath -ItemType Directory -ErrorAction Stop | Out-Null
            $created = $true
            Set-Content -LiteralPath (Join-Path $projectPath 'CMakeLists.txt') -Encoding utf8 -ErrorAction Stop -Value @(
                'cmake_minimum_required(VERSION 3.10)'
                'project(NinjaTest NONE)'
            )
            & cmake -G Ninja -S $projectPath -B $projectPath
            $LASTEXITCODE | Should -Be 0
            (Join-Path $projectPath 'build.ninja') | Should -Exist
        } finally {
            if ($created) {
                Remove-Item -LiteralPath $projectPath -Recurse -Force -ErrorAction Stop
            }
        }
    }

    It "Ninja" {
        "ninja --version" | Should -ReturnZeroExitCode
    }

}

Describe "AWF" -Skip:(Test-IsUbuntu22) {
    It "AWF toolcache directory exists" {
        $awfPath = Join-Path $env:AGENT_TOOLSDIRECTORY "agentic-workflow-firewall-js"
        $awfPath | Should -Exist
    }

    It "At least 3 versions are installed" {
        $awfPath = Join-Path $env:AGENT_TOOLSDIRECTORY "agentic-workflow-firewall-js"
        (Get-ChildItem -Path $awfPath -Directory).Count | Should -BeGreaterOrEqual 3
    }

    It "AWF JS bundle exists" {
        $awfPath = Join-Path $env:AGENT_TOOLSDIRECTORY "agentic-workflow-firewall-js"
        $latestVersion = Get-ChildItem -Path $awfPath -Directory | Sort-Object -Property { [version]$_.Name } -Descending | Select-Object -First 1
        $bundlePath = Join-Path $latestVersion.FullName "x64" "awf-bundle.js"
        $bundlePath | Should -Exist
    }
}

Describe "Copilot CLI" -Skip:(Test-IsUbuntu22) {
    It "Copilot CLI toolcache directory exists" {
        $copilotPath = Join-Path $env:AGENT_TOOLSDIRECTORY "copilot-cli"
        $copilotPath | Should -Exist
    }

    It "Copilot CLI binary exists in toolcache" {
        $arch = if ((uname -m) -eq "aarch64") { "arm64" } else { "x64" }
        $copilotPath = Join-Path $env:AGENT_TOOLSDIRECTORY "copilot-cli"
        $latestVersion = Get-ChildItem -Path $copilotPath -Directory | Sort-Object -Property { [version]$_.Name } -Descending | Select-Object -First 1
        $binPath = Join-Path $latestVersion.FullName $arch "bin" "copilot"
        $binPath | Should -Exist
    }

    It "Copilot CLI toolcache .complete marker exists" {
        $arch = if ((uname -m) -eq "aarch64") { "arm64" } else { "x64" }
        $copilotPath = Join-Path $env:AGENT_TOOLSDIRECTORY "copilot-cli"
        $latestVersion = Get-ChildItem -Path $copilotPath -Directory | Sort-Object -Property { [version]$_.Name } -Descending | Select-Object -First 1
        $completeMarker = Join-Path $latestVersion.FullName "$arch.complete"
        $completeMarker | Should -Exist
    }
}
