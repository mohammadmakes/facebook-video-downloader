# First run: makes the public repository on your GitHub, locks it down, and sends the code.
# Later runs: checks the locks again and sends your changes as a new version.
# It uses the GitHub login on this PC. It never asks for or stores a password.
param([string]$Name = 'facebook-video-downloader', [switch]$Yes)
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$script:out = ''

function Say($text, $color = 'White') { Write-Host $text -ForegroundColor $color }
function Stop-Here($text) { Say "`nStopped: $text" Red; exit 1 }
function Run([string]$exe, [string[]]$with) {
  # Windows PowerShell treats any stderr text as an error, so judge by the exit code only.
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $script:out = (& $exe @with 2>&1 | ForEach-Object { "$_" }) -join "`n"
  $code = $LASTEXITCODE; $ErrorActionPreference = $old
  return $code -eq 0
}
function Api($method, $path, $body) {
  $with = @('api', '--method', $method, $path)
  if ($null -ne $body) {
    $file = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($file, (ConvertTo-Json $body -Depth 10 -Compress))
    $with += @('--input', $file)
  }
  $ok = Run 'gh' $with
  if ($null -ne $body) { Remove-Item $file }
  return $ok
}
function Need($exe, $id, $label) {
  if (Get-Command $exe -ErrorAction SilentlyContinue) { return }
  Say "$label is not on this PC. Installing it from Microsoft's winget..." Yellow
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Stop-Here "install $label yourself, then run this again." }
  winget install --id $id -e --source winget
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
  if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { Stop-Here "$label was installed. Close this window and run publish.bat again." }
}

Need 'git' 'Git.Git' 'Git'
Need 'gh' 'GitHub.cli' 'GitHub CLI'

# --- who is logged in ---
if (-not (Run 'gh' @('auth', 'status', '--hostname', 'github.com'))) {
  Say 'Log in to GitHub in the browser window that opens.' Yellow
  gh auth login --hostname github.com --git-protocol https --web --scopes 'repo,workflow'
}
if (-not (Run 'gh' @('api', '-i', 'user'))) { Stop-Here "GitHub login did not work.`n$out" }
$scopes = [regex]::Match($out, '(?im)^x-oauth-scopes:(.*)$').Groups[1].Value
if ($scopes.Trim() -and $scopes -notmatch '\bworkflow\b') {
  Say 'GitHub asks once more: this app needs permission to add its build file.' Yellow
  gh auth refresh --hostname github.com --scopes 'repo,workflow'
}
# Windows PowerShell drops double quotes inside arguments, so none are used anywhere below.
if (-not (Run 'gh' @('api', 'user', '--jq', '.login,.id'))) { Stop-Here $out }
$login, $id = $out.Trim() -split '\s+'
if (-not $login -or $id -notmatch '^\d+$') { Stop-Here "could not read the GitHub account.`n$out" }
$repo = "$login/$Name"

# --- the repository ---
$isNew = -not (Run 'gh' @('api', "repos/$repo", '--jq', '.private'))
if ($isNew -and $out -notmatch '404') { Stop-Here "could not ask GitHub about $repo.`n$out" }
if (-not $isNew -and $out.Trim() -eq 'true') { Stop-Here "$repo is private. Apps cannot see updates there. Make it public on GitHub, or delete it, then run this again." }
$hasGit = Test-Path (Join-Path $root '.git')
if (-not $isNew -and -not $hasGit -and (Run 'gh' @('api', "repos/$repo/commits?per_page=1", '--jq', 'length'))) {
  # A fresh copy of the project: continue from what is on GitHub, so only the changes go up.
  Say "Connecting this folder to $repo..."
  if (-not (Run 'git' @('init', '-b', 'main'))) { Stop-Here $out }
  if (-not (Run 'git' @('fetch', "https://github.com/$repo.git", 'main'))) { Remove-Item .git -Recurse -Force; Stop-Here "could not read $repo.`n$out" }
  $there = '0.0'
  if (Run 'git' @('show', 'FETCH_HEAD:VERSION')) { $there = $out.Trim() }
  $here = (Get-Content VERSION -Raw).Trim()
  if ([version]$here -lt [version]$there) { Remove-Item .git -Recurse -Force; Stop-Here "this folder holds version $here, and GitHub already has $there. Use the newer folder." }
  if (-not (Run 'git' @('reset', '--soft', 'FETCH_HEAD'))) { Stop-Here $out }
  $hasGit = $true
}
Say "`nGitHub account : $login"
Say "Repository     : https://github.com/$repo"
if ($isNew) {
  Say 'This makes a PUBLIC repository. Everyone can read the code, only you can change it.' Yellow
  if (-not $Yes -and (Read-Host 'Continue? Type yes') -ne 'yes') { Stop-Here 'nothing was changed.' }
  if (-not (Run 'gh' @('repo', 'create', $repo, '--public', '--description', 'Windows app to save public Facebook and Instagram videos as MP4 or MP3'))) { Stop-Here $out }
  Start-Sleep 2
}

# --- the locks, before any code goes up ---
Say "`nSecurity"
$script:bad = @()
function Lock($label, $ok, [switch]$Optional) {
  if ($ok) { Say "  OK    $label" Green; return }
  $why = ($out -split "`n")[0]
  if ($Optional) { Say "  skip  $label ($why)" Yellow } else { Say "  FAIL  $label ($why)" Red; $script:bad += $label }
}
function Ruleset($label, $body) {
  $have = ''
  if (Run 'gh' @('api', "repos/$repo/rulesets", '--jq', '.[]|.id,.name')) {
    $lines = @($out -split "`n" | ForEach-Object { $_.Trim() })
    $at = [Array]::IndexOf($lines, $body.name)
    if ($at -gt 0) { $have = $lines[$at - 1] }
  }
  if ($have) { Lock $label (Api 'PUT' "repos/$repo/rulesets/$have" $body) } else { Lock $label (Api 'POST' "repos/$repo/rulesets" $body) }
}
$main = @{ ref_name = @{ include = @('refs/heads/main'); exclude = @() } }
Ruleset 'Only you can push to main' @{
  name = 'main - only the owner pushes'; target = 'branch'; enforcement = 'active'; conditions = $main
  bypass_actors = @(@{ actor_type = 'User'; actor_id = [int]$id; bypass_mode = 'always' })
  rules = @(@{ type = 'update' }, @{ type = 'creation' })
}
Ruleset 'main cannot be deleted or rewritten' @{
  name = 'main - history is kept'; target = 'branch'; enforcement = 'active'; conditions = $main; bypass_actors = @()
  rules = @(@{ type = 'deletion' }, @{ type = 'non_fast_forward' })
}
Ruleset 'Released versions cannot be moved or deleted' @{
  name = 'versions - never changed'; target = 'tag'; enforcement = 'active'; bypass_actors = @()
  conditions = @{ ref_name = @{ include = @('refs/tags/v*'); exclude = @() } }
  rules = @(@{ type = 'update' }, @{ type = 'deletion' }, @{ type = 'non_fast_forward' })
}
$null = Api 'PUT' "repos/$repo/immutable-releases" $null
$isOn = Run 'gh' @('api', "repos/$repo/immutable-releases", '--jq', '.enabled')
Lock 'Setup files cannot be swapped after release' ($isOn -and $out.Trim() -eq 'true')
Lock 'Build robot: only GitHub''s own actions, exact versions' ((Api 'PUT' "repos/$repo/actions/permissions" @{ enabled = $true; allowed_actions = 'selected'; sha_pinning_required = $true }) -and
  (Api 'PUT' "repos/$repo/actions/permissions/selected-actions" @{ github_owned_allowed = $true; verified_allowed = $false; patterns_allowed = @() }))
Lock 'Build robot: read-only unless the release step' (Api 'PUT' "repos/$repo/actions/permissions/workflow" @{ default_workflow_permissions = 'read'; can_approve_pull_request_reviews = $false })
Lock 'Strangers'' code never runs without your approval' (Api 'PUT' "repos/$repo/actions/permissions/fork-pr-contributor-approval" @{ approval_policy = 'all_external_contributors' })
$ok = Api 'PUT' "repos/$repo/environments/release" @{ deployment_branch_policy = @{ protected_branches = $false; custom_branch_policies = $true } }
if ($ok) {
  $names = ''
  if (Run 'gh' @('api', "repos/$repo/environments/release/deployment-branch-policies", '--jq', '.branch_policies[].name')) { $names = $out }
  if (($names -split "`n") -notcontains 'main') { $ok = Api 'POST' "repos/$repo/environments/release/deployment-branch-policies" @{ name = 'main'; type = 'branch' } }
}
Lock 'Releases come only from main' $ok
Lock 'Passwords and tokens are blocked from being pushed' (Api 'PATCH' "repos/$repo" @{ security_and_analysis = @{ secret_scanning = @{ status = 'enabled' }; secret_scanning_push_protection = @{ status = 'enabled' } } })
Lock 'Only you can open pull requests' (Api 'PATCH' "repos/$repo" @{ pull_request_creation_policy = 'collaborators_only'; has_wiki = $false; has_projects = $false }) -Optional
Lock 'Warnings about unsafe libraries' (Api 'PUT' "repos/$repo/vulnerability-alerts" $null) -Optional

if (Run 'gh' @('api', "repos/$repo/collaborators", '--jq', '.[].login')) {
  $others = @($out -split "`n" | Where-Object { $_.Trim() -and $_.Trim() -ne $login })
  if ($others) { Say "  NOTE  these people also have access: $($others -join ', '). Remove them if you did not add them." Yellow }
}
if ($bad) { Stop-Here "the code was NOT sent, because a lock is missing: $($bad -join '; '). Send me this whole window." }

# --- the code ---
if (-not $hasGit) { if (-not (Run 'git' @('init', '-b', 'main'))) { Stop-Here $out } }
$null = Run 'git' @('config', 'user.name', $login)
$null = Run 'git' @('config', 'user.email', "$id+$login@users.noreply.github.com")  # keeps your real address private
if (-not (Run 'git' @('add', '-A'))) { Stop-Here $out }
$null = Run 'git' @('status', '--porcelain')
if ($out.Trim()) {
  Say "`nWhat goes up:"
  $lines = @($out -split "`n" | Where-Object { $_ -notmatch 'windows/vendor/' })
  $lines | Select-Object -First 40 | ForEach-Object { Say "  $_" Gray }
  $msg = 'First release'
  if ($hasGit) {
    $msg = ''
    # news.txt changed too: it already says what is new
    if (Run 'git' @('diff', '--cached', '--name-only', '--', 'windows/news.txt')) {
      if ($out.Trim() -and (Test-Path windows/news.txt)) { $msg = [IO.File]::ReadAllText((Join-Path $root 'windows/news.txt')).Trim() }
    }
    if ($msg) { Say "`nWhat is new:"; Say $msg Gray }
    while (-not $msg.Trim()) { $msg = Read-Host 'What is new? (people see this in the app)' }
  }
  $file = [IO.Path]::GetTempFileName()
  [IO.File]::WriteAllText($file, $msg)
  $ok = Run 'git' @('commit', '-F', $file)
  Remove-Item $file
  if (-not $ok) { Stop-Here $out }
}
if (-not (Run 'git' @('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential', 'push', "https://github.com/$repo.git", 'HEAD:refs/heads/main'))) {
  Stop-Here "GitHub did not take the code.`n$out"
}
if ($out -match 'up-to-date') { Say "`nNothing new to send. The locks are in place." Green; exit 0 }
Say "`nSent. GitHub now builds and tests the setup file. It takes about 5 to 10 minutes." Green
Say "Progress : https://github.com/$repo/actions"
Say "Download : https://github.com/$repo/releases/latest"
Say "`nLast step, only you can do it: turn on two-factor login if it is off." Yellow
Say 'https://github.com/settings/security'
if (-not $Yes) { Start-Process "https://github.com/$repo/actions" }
exit 0
