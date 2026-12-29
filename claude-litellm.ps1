# Run Claude Code through the local LiteLLM proxy, on the Claude subscription setup-token.
# Usage: .\claude-litellm.ps1            (interactive)
#        .\claude-litellm.ps1 -p "hello" (any claude arguments)
$here = $PSScriptRoot
function Get-EnvValue($file, $name) {
  (Get-Content $file | Where-Object { $_ -match "^$name=" } | Select-Object -First 1) -replace "^$name=", ""
}
$key   = Get-EnvValue "$here\.env" "LITELLM_VIRTUAL_KEY"
$token = Get-EnvValue "$here\..\opencode-pdlc\.env" "CLAUDE_SETUP_TOKEN"
Remove-Item Env:ANTHROPIC_API_KEY, Env:ANTHROPIC_AUTH_TOKEN -ErrorAction SilentlyContinue
$env:CLAUDE_CODE_OAUTH_TOKEN  = $token
$env:ANTHROPIC_BASE_URL       = "http://127.0.0.1:4000"
$env:ANTHROPIC_CUSTOM_HEADERS = "x-litellm-api-key: Bearer $key"
claude @args
