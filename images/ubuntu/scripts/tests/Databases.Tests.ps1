Describe "PostgreSQL" {
    It "PostgreSQL Service" {
        if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
            & /usr/bin/systemctl is-active --quiet postgresql
            if ($LASTEXITCODE -ne 0) {
                Set-ItResult -Skipped -Because "PostgreSQL is not active on this live host."
                return
            }
            "pg_isready -h /var/run/postgresql -p 5432 -t 5" | Should -ReturnZeroExitCode
            return
        }
        "sudo systemctl start postgresql" | Should -ReturnZeroExitCode
        "pg_isready" | Should -OutputTextMatchingRegex "/var/run/postgresql:5432 - accepting connections"
        "sudo systemctl stop postgresql" | Should -ReturnZeroExitCode
    }

    It "PostgreSQL version should correspond to the version in the toolset" {
        $toolsetVersion = (Get-ToolsetContent).postgresql.version
        # Client version
        (psql --version).split()[-1] | Should -BeLike "$toolsetVersion*"
        # Server version
        (pg_config --version).split()[-1] | Should -BeLike "$toolsetVersion*"
    }
}

Describe "MySQL" {
    It "MySQL CLI" {
        "mysql -V" | Should -ReturnZeroExitCode
    }

    It "MySQL Service" {
        if ($env:LIVE_HOST_PROVISIONING -eq 'true') {
            & /usr/bin/systemctl is-active --quiet mysql
            if ($LASTEXITCODE -ne 0) {
                Set-ItResult -Skipped -Because "MySQL is not active on this live host."
                return
            }
            "mysqladmin --no-defaults --protocol=socket --socket=/var/run/mysqld/mysqld.sock --connect-timeout=5 ping" | Should -ReturnZeroExitCode
            return
        }
        "sudo systemctl start mysql" | Should -ReturnZeroExitCode
        mysql -s -N -h localhost -uroot -proot -e "select count(*) from mysql.user where user='root' and authentication_string is null;" | Should -BeExactly 0
        "sudo mysql -vvv -e 'CREATE DATABASE smoke_test' -uroot -proot" | Should -ReturnZeroExitCode
        "sudo mysql -vvv -e 'DROP DATABASE smoke_test' -uroot -proot" | Should -ReturnZeroExitCode
        "sudo systemctl stop mysql" | Should -ReturnZeroExitCode
    }
}
