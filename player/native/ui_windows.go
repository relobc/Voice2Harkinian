package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"unsafe"
)

var user = syscall.NewLazyDLL("user32.dll")
var gdi = syscall.NewLazyDLL("gdi32.dll")
var createWindow = user.NewProc("CreateWindowExW")
var sendMessage = user.NewProc("SendMessageW")
var setText = user.NewProc("SetWindowTextW")
var defaultProc = user.NewProc("DefWindowProcW")
var moduleHandle = kernel.NewProc("GetModuleHandleW")
var instance uintptr
var controls struct{ connection, version, detail, pack, count, volume, slider, start, stop, install, folder uintptr }
var background, font, titleFont uintptr
var updates = make(chan gameStatus, 1)
var configurations = make(chan settings, 1)
var results = make(chan packResult, 1)
var done = make(chan struct{})
var activePack pack
var pref preferences
var playing, busy bool
var appDir string
var launch uintptr

type preferences struct {
	Folder string
	Volume int
}
type packResult struct {
	data    pack
	dir     string
	err     error
	initial bool
}
type windowClass struct {
	size, style                   uint32
	procedure                     uintptr
	classExtra, windowExtra       int32
	instance, icon, cursor, brush uintptr
	menu, class                   *uint16
	smallIcon                     uintptr
}
type point struct{ x, y int32 }
type message struct {
	hwnd    uintptr
	id      uint32
	w, l    uintptr
	time    uint32
	point   point
	private uint32
}
type openFile struct {
	size                      uint32
	owner, instance           uintptr
	filter, customFilter      *uint16
	maxCustom, filterIndex    uint32
	file                      *uint16
	maxFile                   uint32
	fileTitle                 *uint16
	maxFileTitle              uint32
	initialDir, title         *uint16
	flags                     uint32
	fileOffset, fileExtension uint16
	defaultExt                *uint16
	customData, hook          uintptr
	template                  *uint16
	reserved                  uintptr
	reservedFlags, flagsEx    uint32
}
type browseInfo struct {
	owner, root     uintptr
	display, title  *uint16
	flags           uint32
	callback, param uintptr
	icon            int32
}

func text(w uintptr, s string) {
	value, _ := syscall.UTF16PtrFromString(s)
	setText.Call(w, uintptr(unsafe.Pointer(value)))
	runtime.KeepAlive(value)
}
func color(r, g, b uintptr) uintptr { return r | g<<8 | b<<16 }
func label(w uintptr, s string, x, y, width, height int, large bool) uintptr {
	h := control(w, "STATIC", s, 0, x, y, width, height, 0)
	if large {
		sendMessage.Call(h, 0x30, titleFont, 1)
	}
	return h
}
func control(parent uintptr, class, caption string, style uintptr, x, y, w, h, id int) uintptr {
	c, _ := syscall.UTF16PtrFromString(class)
	t, _ := syscall.UTF16PtrFromString(caption)
	handle, _, _ := createWindow.Call(0, uintptr(unsafe.Pointer(c)), uintptr(unsafe.Pointer(t)), 0x50000000|style,
		uintptr(x), uintptr(y), uintptr(w), uintptr(h), parent, uintptr(id), instance, 0)
	runtime.KeepAlive(c)
	runtime.KeepAlive(t)
	sendMessage.Call(handle, 0x30, font, 1)
	return handle
}
func button(parent uintptr, caption string, x, y, w, id int) uintptr {
	return control(parent, "BUTTON", caption, 0x10000, x, y, w, 34, id)
}
func browseFolder(owner uintptr) string {
	shell := syscall.NewLazyDLL("shell32.dll")
	var display [260]uint16
	prompt, _ := syscall.UTF16PtrFromString("Choose the folder containing your dialogue WAVs")
	info := browseInfo{owner: owner, display: &display[0], title: prompt, flags: 0x51}
	pid, _, _ := shell.NewProc("SHBrowseForFolderW").Call(uintptr(unsafe.Pointer(&info)))
	if pid == 0 {
		return ""
	}
	defer syscall.NewLazyDLL("ole32.dll").NewProc("CoTaskMemFree").Call(pid)
	var path [260]uint16
	ok, _, _ := shell.NewProc("SHGetPathFromIDListW").Call(pid, uintptr(unsafe.Pointer(&path[0])))
	if ok == 0 {
		return ""
	}
	return syscall.UTF16ToString(path[:])
}
func browseZIP(owner uintptr) string {
	var path [32768]uint16
	filter := []uint16{'Z', 'I', 'P', ' ', 'v', 'o', 'i', 'c', 'e', ' ', 'p', 'a', 'c', 'k', 's', 0, '*', '.', 'z', 'i', 'p', 0, 0}
	dialog := openFile{owner: owner, file: &path[0], maxFile: uint32(len(path)), filter: &filter[0], flags: 0x1808}
	dialog.size = uint32(unsafe.Sizeof(dialog))
	ok, _, _ := syscall.NewLazyDLL("comdlg32.dll").NewProc("GetOpenFileNameW").Call(uintptr(unsafe.Pointer(&dialog)))
	if ok == 0 {
		return ""
	}
	return syscall.UTF16ToString(path[:])
}
func savePreferences() {
	if appDir == "" {
		return
	}
	if err := os.MkdirAll(appDir, 0700); err != nil {
		return
	}
	data, _ := json.MarshalIndent(pref, "", "  ")
	_ = os.WriteFile(filepath.Join(appDir, "settings.json"), data, 0600)
}
func sendSettings() {
	cfg := settings{playing, pref.Volume, activePack.files}
	select {
	case <-configurations:
	default:
	}
	configurations <- cfg
}
func updateButtons() {
	enable := user.NewProc("EnableWindow")
	set := func(w uintptr, enabled bool) {
		value := uintptr(0)
		if enabled {
			value = 1
		}
		enable.Call(w, value)
	}
	set(controls.start, !playing && len(activePack.files) > 0)
	set(controls.stop, playing)
	set(controls.install, !busy)
	set(controls.folder, !busy)
}
func loadPack(dir string, archive, initial bool) {
	busy = true
	updateButtons()
	if !initial {
		text(controls.pack, "Reading voice pack…")
	}
	go func() {
		var selected pack
		var err error
		if archive {
			selected, err = installPack(dir, filepath.Join(appDir, "packs"))
			if err == nil {
				for _, f := range selected.files {
					dir = filepath.Dir(f)
					break
				}
			}
		} else {
			selected, err = folderPack(dir)
		}
		select {
		case results <- packResult{selected, dir, err, initial}:
		case <-done:
		}
	}()
}
func popup(w uintptr, caption, body string, kind uintptr) {
	captionText, _ := syscall.UTF16PtrFromString(caption)
	bodyText, _ := syscall.UTF16PtrFromString(body)
	user.NewProc("MessageBoxW").Call(w, uintptr(unsafe.Pointer(bodyText)), uintptr(unsafe.Pointer(captionText)), kind)
	runtime.KeepAlive(captionText)
	runtime.KeepAlive(bodyText)
}
func event(w uintptr, msg uint32, arg, l uintptr) uintptr {
	switch msg {
	case 0x111:
		switch arg & 0xffff {
		case 10:
			if path := browseFolder(w); path != "" && !busy {
				loadPack(path, false, false)
			}
		case 11:
			if appDir == "" {
				popup(w, "Voice pack", "Windows local application data directory is unavailable.", 0x10)
				return 0
			}
			if path := browseZIP(w); path != "" && !busy {
				loadPack(path, true, false)
			}
		case 12:
			playing = len(activePack.files) > 0
			sendSettings()
			updateButtons()
		case 13:
			playing = false
			sendSettings()
			updateButtons()
		}
		return 0
	case 0x114:
		if l == controls.slider {
			position, _, _ := sendMessage.Call(controls.slider, 0x400, 0, 0)
			pref.Volume = int(position)
			text(controls.volume, fmt.Sprintf("Voice volume   %d%%", pref.Volume))
			sendSettings()
		}
		return 0
	case 0x113:
		select {
		case status := <-updates:
			text(controls.connection, status.connection)
			text(controls.version, "Game version  "+status.version)
			text(controls.detail, status.detail)
		default:
		}
		select {
		case result := <-results:
			busy = false
			text(controls.pack, activePack.name)
			if result.err != nil {
				if !result.initial {
					popup(w, "Voice pack", result.err.Error(), 0x10)
				}
			} else {
				playing = false
				activePack = result.data
				pref.Folder = result.dir
				text(controls.pack, activePack.name)
				text(controls.count, fmt.Sprintf("%d voice lines", len(activePack.files)))
				sendSettings()
				savePreferences()
			}
			updateButtons()
		default:
		}
		return 0
	case 0x138:
		shade := color(219, 224, 241)
		if l == controls.connection {
			shade = color(224, 196, 132)
		}
		gdi.NewProc("SetTextColor").Call(arg, shade)
		gdi.NewProc("SetBkMode").Call(arg, 1)
		return background
	case 2:
		close(done)
		savePreferences()
		user.NewProc("PostQuitMessage").Call(0)
		return 0
	}
	result, _, _ := defaultProc.Call(w, uintptr(msg), arg, l)
	return result
}
func makeFont(height, weight uintptr) uintptr {
	face, _ := syscall.UTF16PtrFromString("Segoe UI")
	result, _, _ := gdi.NewProc("CreateFontW").Call(height, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, uintptr(unsafe.Pointer(face)))
	runtime.KeepAlive(face)
	return result
}
func main() {
	runtime.LockOSThread()
	user.NewProc("SetProcessDPIAware").Call()
	ole := syscall.NewLazyDLL("ole32.dll")
	ole.NewProc("OleInitialize").Call(0)
	defer ole.NewProc("OleUninitialize").Call()
	syscall.NewLazyDLL("comctl32.dll").NewProc("InitCommonControls").Call()
	if local := strings.TrimSpace(os.Getenv("LOCALAPPDATA")); local != "" {
		appDir = filepath.Join(local, "Voice2Harkinian Player Alpha")
	}
	pref.Volume = 85
	if appDir != "" {
		if data, err := os.ReadFile(filepath.Join(appDir, "settings.json")); err == nil {
			_ = json.Unmarshal(data, &pref)
		}
	}
	if pref.Volume < 0 || pref.Volume > 100 {
		pref.Volume = 85
	}
	activePack.name = "No voice pack selected"
	instance, _, _ = moduleHandle.Call(0)
	background, _, _ = gdi.NewProc("CreateSolidBrush").Call(color(20, 24, 37))
	font = makeFont(17, 400)
	titleFont = makeFont(31, 650)
	class, _ := syscall.UTF16PtrFromString("Voice2HarkinianAlpha")
	title, _ := syscall.UTF16PtrFromString("Voice2Harkinian Player · Alpha")
	cursor, _, _ := user.NewProc("LoadCursorW").Call(0, 32512)
	wc := windowClass{style: 3, procedure: syscall.NewCallback(event), instance: instance,
		cursor: cursor, brush: background, class: class}
	wc.size = uint32(unsafe.Sizeof(wc))
	registered, _, err := user.NewProc("RegisterClassExW").Call(uintptr(unsafe.Pointer(&wc)))
	if registered == 0 {
		popup(0, "Player could not start", err.Error(), 0x10)
		return
	}
	launch, _, err = createWindow.Call(0, uintptr(unsafe.Pointer(class)), uintptr(unsafe.Pointer(title)), 0x00ca0000,
		0x80000000, 0x80000000, 648, 468, 0, 0, instance, 0)
	runtime.KeepAlive(title)
	runtime.KeepAlive(class)
	if launch == 0 {
		popup(0, "Player could not start", err.Error(), 0x10)
		return
	}
	label(launch, "Voice2Harkinian", 24, 15, 565, 40, true)
	label(launch, "PLAYER ALPHA   /   TWILIGHT OVER TERMINA", 26, 57, 565, 26, false)
	controls.connection = label(launch, "Looking for 2Ship…", 26, 98, 565, 24, false)
	controls.version = label(launch, "Game version  —", 26, 126, 565, 22, false)
	controls.detail = label(launch, "", 26, 154, 580, 53, false)
	controls.pack = label(launch, activePack.name, 26, 212, 580, 24, false)
	controls.count = label(launch, "0 voice lines", 26, 239, 580, 24, false)
	controls.folder = button(launch, "Choose WAV folder", 26, 268, 180, 10)
	controls.install = button(launch, "Install pack ZIP", 216, 268, 155, 11)
	controls.volume = label(launch, fmt.Sprintf("Voice volume   %d%%", pref.Volume), 26, 316, 580, 22, false)
	controls.slider = control(launch, "msctls_trackbar32", "", 0x10010, 23, 337, 372, 30, 20)
	sendMessage.Call(controls.slider, 0x406, 1, 100<<16)
	sendMessage.Call(controls.slider, 0x405, 1, uintptr(pref.Volume))
	controls.start = button(launch, "Start playback", 26, 382, 153, 12)
	controls.stop = button(launch, "Stop playback", 190, 382, 153, 13)
	updateButtons()
	go gameLoop(configurations, updates, done)
	sendSettings()
	if pref.Folder != "" {
		loadPack(pref.Folder, false, true)
	} else if exe, err := os.Executable(); err == nil {
		local := filepath.Join(filepath.Dir(exe), "audio")
		if info, err := os.Stat(local); err == nil && info.IsDir() {
			loadPack(local, false, true)
		}
	}
	user.NewProc("SetTimer").Call(launch, 1, 100, 0)
	user.NewProc("ShowWindow").Call(launch, 1)
	var m message
	for {
		ok, _, _ := user.NewProc("GetMessageW").Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(ok) <= 0 {
			break
		}
		handled, _, _ := user.NewProc("IsDialogMessageW").Call(launch, uintptr(unsafe.Pointer(&m)))
		if handled == 0 {
			user.NewProc("TranslateMessage").Call(uintptr(unsafe.Pointer(&m)))
			user.NewProc("DispatchMessageW").Call(uintptr(unsafe.Pointer(&m)))
		}
	}
}
