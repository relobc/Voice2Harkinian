# Build the native Player

The release uses Go 1.23.12, targets Windows x64, and has no third-party Go packages. From the repository root in PowerShell:

```powershell
cd player\native
$env:GOOS = 'windows'
$env:GOARCH = 'amd64'
$env:CGO_ENABLED = '0'
go test -v .
go build -buildvcs=false -trimpath -ldflags="-s -w -H windowsgui" -o Voice2Harkinian-Player.exe .
Get-FileHash .\Voice2Harkinian-Player.exe -Algorithm SHA256
```

On a non-Windows host run `go test -v .` before setting the cross-compilation variables. The Go toolchain is required for developers only. The executable uses Windows system libraries for process discovery, read-only monitoring and WAV playback. Studio remains a separate Python application. The exact supported 2Ship fingerprint is recorded in the release notes.
