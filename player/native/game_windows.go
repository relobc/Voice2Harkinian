package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

var kernel = syscall.NewLazyDLL("kernel32.dll")
var snapshot = kernel.NewProc("CreateToolhelp32Snapshot")
var closeHandle = kernel.NewProc("CloseHandle")
var openProcess = kernel.NewProc("OpenProcess")
var readMemory = kernel.NewProc("ReadProcessMemory")
var waitHandle = kernel.NewProc("WaitForSingleObject")
var processesFirst = kernel.NewProc("Process32FirstW")
var processesNext = kernel.NewProc("Process32NextW")
var modulesFirst = kernel.NewProc("Module32FirstW")

type processEntry struct {
	size, usage, pid        uint32
	heap                    uintptr
	module, threads, parent uint32
	priority                int32
	flags                   uint32
	exe                     [260]uint16
}
type moduleEntry struct {
	size, id, pid, global, usage uint32
	base                         uintptr
	imageSize                    uint32
	module                       uintptr
	name                         [256]uint16
	path                         [260]uint16
}

func findGame() (uint32, error) {
	h, _, err := snapshot.Call(2, 0)
	if h == ^uintptr(0) {
		return 0, err
	}
	defer closeHandle.Call(h)
	var e processEntry
	e.size = uint32(unsafe.Sizeof(e))
	ok, _, last := processesFirst.Call(h, uintptr(unsafe.Pointer(&e)))
	if ok == 0 {
		return 0, last
	}
	var pid uint32
	for ok != 0 {
		if strings.EqualFold(syscall.UTF16ToString(e.exe[:]), "2ship.exe") {
			if pid != 0 {
				return 0, fmt.Errorf("Multiple 2ship.exe processes are running. Close the extra copies.")
			}
			pid = e.pid
		}
		ok, _, _ = processesNext.Call(h, uintptr(unsafe.Pointer(&e)))
	}
	return pid, nil
}
func module(pid uint32) (moduleEntry, error) {
	var e moduleEntry
	e.size = uint32(unsafe.Sizeof(e))
	h, _, err := snapshot.Call(8, uintptr(pid))
	if h == ^uintptr(0) {
		return e, err
	}
	defer closeHandle.Call(h)
	ok, _, err := modulesFirst.Call(h, uintptr(unsafe.Pointer(&e)))
	if ok == 0 {
		return e, err
	}
	return e, nil
}
func checksum(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err = io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}
func fileVersion(path string) string {
	dll := syscall.NewLazyDLL("version.dll")
	sizeAPI := dll.NewProc("GetFileVersionInfoSizeW")
	infoAPI := dll.NewProc("GetFileVersionInfoW")
	query := dll.NewProc("VerQueryValueW")
	name, _ := syscall.UTF16PtrFromString(path)
	size, _, _ := sizeAPI.Call(uintptr(unsafe.Pointer(name)), 0)
	if size == 0 || size > 1<<20 {
		return "Unknown"
	}
	data := make([]byte, size)
	ok, _, _ := infoAPI.Call(uintptr(unsafe.Pointer(name)), 0, size, uintptr(unsafe.Pointer(&data[0])))
	if ok == 0 {
		return "Unknown"
	}
	root, _ := syscall.UTF16PtrFromString("\\")
	var value *[13]uint32
	var length uint32
	ok, _, _ = query.Call(uintptr(unsafe.Pointer(&data[0])), uintptr(unsafe.Pointer(root)),
		uintptr(unsafe.Pointer(&value)), uintptr(unsafe.Pointer(&length)))
	if ok == 0 || length < 52 || value == nil || value[0] != 0xfeef04bd {
		return "Unknown"
	}
	return fmt.Sprintf("%d.%d.%d.%d", value[2]>>16, value[2]&65535, value[3]>>16, value[3]&65535)
}

type settings struct {
	enabled bool
	volume  int
	files   map[page]string
}
type gameStatus struct{ connection, version, detail string }

func gameLoop(in <-chan settings, out chan gameStatus, done <-chan struct{}) {
	var cfg settings
	var current gameStatus
	set := func(status gameStatus) {
		if current == status {
			return
		}
		current = status
		select {
		case <-out:
		default:
		}
		select {
		case out <- status:
		case <-done:
		}
	}
	ticker := time.NewTicker(10 * time.Millisecond)
	defer ticker.Stop()
	var sound wavePlayer
	defer sound.stop()
	var play playback
	var handle, base uintptr
	var pid uint32
	var next time.Time
	var version string
	var compatibility gameStatus
	disconnect := func() {
		play.silence(sound.stop)
		play = playback{}
		if handle != 0 {
			closeHandle.Call(handle)
		}
		handle, base, pid = 0, 0, 0
	}
	defer disconnect()
	for {
		select {
		case <-done:
			return
		case cfg = <-in:
			sound.volume = cfg.volume
			if !cfg.enabled {
				play.silence(sound.stop)
				play = playback{}
			}
		case <-ticker.C:
		}
		if handle != 0 {
			state, _, _ := waitHandle.Call(handle, 0)
			if state != 258 {
				disconnect()
			}
		}
		if time.Now().After(next) {
			next = time.Now().Add(time.Second)
			if handle == 0 {
				found, err := findGame()
				if err != nil {
					set(gameStatus{"Detection error", "—", err.Error()})
					continue
				}
				if found == 0 {
					pid = 0
					set(gameStatus{"Waiting for game", "—", "Start 2 Ship 2 Harkinian to connect."})
					continue
				}
				if found != pid {
					entry, err := module(found)
					if err != nil {
						set(gameStatus{"Cannot inspect game", "Unknown", err.Error()})
						continue
					}
					filename := syscall.UTF16ToString(entry.path[:])
					version = fileVersion(filename)
					hash, err := checksum(filename)
					if err != nil {
						set(gameStatus{"Cannot verify build", version, err.Error()})
						continue
					}
					pid = found
					if hash != executableHash {
						compatibility = gameStatus{"Unsupported game build", version, "Use the exact supported Windows 5.0.1 build. SHA-256: " + hash}
						base = 0
					} else {
						version = "5.0.1"
						base = entry.base
					}
				}
				if base == 0 {
					set(compatibility)
					continue
				}
				handle, _, err = openProcess.Call(0x00100010, 0, uintptr(pid))
				if handle == 0 {
					set(gameStatus{"Cannot connect", version, "Game memory could not be opened: " + err.Error()})
					continue
				}
				set(gameStatus{"Connected", version, "Compatible build detected."})
			}
		}
		if handle == 0 || !cfg.enabled {
			continue
		}
		read := func(address uintptr, length int) ([]byte, error) {
			data := make([]byte, length)
			var count uintptr
			ok, _, err := readMemory.Call(handle, address, uintptr(unsafe.Pointer(&data[0])), uintptr(length), uintptr(unsafe.Pointer(&count)))
			if ok == 0 {
				return nil, err
			}
			if count != uintptr(length) {
				return nil, syscall.Errno(299)
			}
			return data, nil
		}
		box, err := readTextbox(read, base)
		if err != nil {
			play.silence(sound.stop)
			play.observed = false
			if err != syscall.Errno(299) && err != syscall.Errno(487) && err != syscall.Errno(998) {
				disconnect()
				set(gameStatus{"Connection interrupted", version, err.Error()})
			}
			continue
		}
		if err = play.update(box, cfg.files, sound.play, sound.stop); err != nil {
			set(gameStatus{"Connected", version, "Audio error: " + err.Error()})
		}
	}
}
