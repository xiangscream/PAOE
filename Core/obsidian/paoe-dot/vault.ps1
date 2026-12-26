# Secrets enter over the private process pipe, never via a file or command-line argument.
$ErrorActionPreference = "Stop"
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $vault = [Windows.Security.Credentials.PasswordVault,Windows.Security.Credentials,ContentType=WindowsRuntime]::new()
    $result = @{}
    foreach ($name in @("DOT_RELAY_KEY", "DOT_SITE_ACCESS")) {
        if ($null -ne $request.keys) {
            $password = [string]$request.keys.$name
            if ($password) {
                $item = [Windows.Security.Credentials.PasswordCredential,Windows.Security.Credentials,ContentType=WindowsRuntime]::new($request.resource,$name,$password)
                $vault.Add($item)
            }
        } else {
            try {
                $item = $vault.Retrieve($request.resource,$name)
                $item.RetrievePassword()
                $result[$name] = $item.Password
            } catch {
                if ($name -eq "DOT_RELAY_KEY") { throw }
            }
        }
    }
    [Console]::Out.Write(($result | ConvertTo-Json -Compress))
} catch {
    [Console]::Error.WriteLine("Credential store unavailable.")
    exit 1
}
