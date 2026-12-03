# DS/user executes. Codex has not run this script or any Git commands for this version.
param(
    [string]$Destination = 'D:\Research\MultiSessionCollab-mathhard-parallel-v2-2048'
)
$ErrorActionPreference = 'Stop'
$sourceDirectory = $PSScriptRoot
$baseWorktree = 'D:\Research\MultiSessionCollab-versions\combined-v4'
$baseCommit = '2ddd29dc71cad77a80de795b59361d82fdf16db8'
$targetDirectory = [System.IO.Path]::GetFullPath($Destination).TrimEnd('\')
$allowedRoot = [System.IO.Path]::GetFullPath('D:\Research').TrimEnd('\') + '\'
if (-not $targetDirectory.StartsWith($allowedRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Destination must stay inside D:\Research.'
}
if (Test-Path -LiteralPath $targetDirectory) {
    throw 'Destination already exists. Inspect it; this deployment never overwrites an existing version.'
}
if (Test-Path -LiteralPath (Join-Path $sourceDirectory '.git')) {
    throw 'Source is expected to be the independent snapshot, without .git.'
}
& git -C $baseWorktree cat-file -e $baseCommit
if ($LASTEXITCODE -ne 0) { throw 'Required v4 base commit not found.' }
& git -C $baseWorktree worktree add $targetDirectory -b codex/mathhard-parallel-v2-2048 $baseCommit
if ($LASTEXITCODE -ne 0) { throw 'Worktree creation failed; no overlay copied.' }
# Restore byte-identical copied source, including cached inputs. No credential file is present.
Get-ChildItem -LiteralPath $sourceDirectory -Force | ForEach-Object {
    if ($_.Name -in @('.git', '.env', '.venv', 'outputs', '__pycache__')) { return }
    Copy-Item -LiteralPath $_.FullName -Destination $targetDirectory -Recurse -Force
}
Write-Output "DEPLOYED: $targetDirectory"
Write-Output 'Base preserved; branch codex/mathhard-parallel-v2-2048. Checks have NOT been run.'
Write-Output 'Use the execution instructions; do not launch the full experiment before offline checks pass.'
