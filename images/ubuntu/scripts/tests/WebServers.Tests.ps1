Describe "Apache" {
    It "Apache CLI" {
        "apache2 -v" | Should -ReturnZeroExitCode
    }

    It "Apache Service" {
        if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
            & /usr/bin/systemctl is-active --quiet apache2
            if ($LASTEXITCODE -ne 0) {
                Set-ItResult -Skipped -Because "Apache is not active on this live host."
                return
            }
            "apachectl configtest" | Should -ReturnZeroExitCode
            return
        }
        "sudo systemctl start apache2" | Should -ReturnZeroExitCode
        "apachectl configtest" | Should -ReturnZeroExitCode
        "sudo systemctl stop apache2" | Should -ReturnZeroExitCode
    }
}

Describe "Nginx" {
    It "Nginx CLI" {
        "nginx -v" | Should -ReturnZeroExitCode
    }

    It "Nginx Service" {
        if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
            & /usr/bin/systemctl is-active --quiet nginx
            if ($LASTEXITCODE -ne 0) {
                Set-ItResult -Skipped -Because "Nginx is not active on this live host."
                return
            }
            "sudo -n nginx -t" | Should -ReturnZeroExitCode
            return
        }
        "sudo systemctl start nginx" | Should -ReturnZeroExitCode
        "sudo nginx -t" | Should -ReturnZeroExitCode
        "sudo systemctl stop nginx" | Should -ReturnZeroExitCode
    }
}
