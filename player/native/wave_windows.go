package main

import (
	"encoding/binary"
	"fmt"
	"runtime"
	"syscall"
	"unsafe"
)

var winmm = syscall.NewLazyDLL("winmm.dll")
var waveOpen = winmm.NewProc("waveOutOpen")
var wavePrepare = winmm.NewProc("waveOutPrepareHeader")
var waveWrite = winmm.NewProc("waveOutWrite")
var waveReset = winmm.NewProc("waveOutReset")
var waveUnprepare = winmm.NewProc("waveOutUnprepareHeader")
var waveClose = winmm.NewProc("waveOutClose")

type waveHeader struct {
	data             uintptr
	length, recorded uint32
	user             uintptr
	flags, loops     uint32
	next, reserved   uintptr
}
type wavePlayer struct {
	volume int
	handle uintptr
	header *waveHeader
	data   []byte
	pin    runtime.Pinner
}

func (p *wavePlayer) stop() {
	if p.handle != 0 {
		waveReset.Call(p.handle)
		waveUnprepare.Call(p.handle, uintptr(unsafe.Pointer(p.header)), unsafe.Sizeof(*p.header))
		waveClose.Call(p.handle)
		p.handle = 0
	}
	p.pin.Unpin()
	p.header, p.data = nil, nil
}
func (p *wavePlayer) play(path string) error {
	p.stop()
	format, data, err := readWAV(path)
	if err != nil {
		return err
	}
	if p.volume == 0 {
		return nil
	}
	for i := 0; i < len(data); i += 2 {
		sample := int(int16(binary.LittleEndian.Uint16(data[i:])))
		binary.LittleEndian.PutUint16(data[i:], uint16(int16(sample*p.volume/100)))
	}
	result, _, _ := waveOpen.Call(uintptr(unsafe.Pointer(&p.handle)), 0xffffffff,
		uintptr(unsafe.Pointer(&format)), 0, 0, 0)
	if result != 0 {
		return fmt.Errorf("could not open audio output (Windows error %d)", result)
	}
	p.data = data
	p.header = &waveHeader{data: uintptr(unsafe.Pointer(&data[0])), length: uint32(len(data))}
	p.pin.Pin(&data[0])
	p.pin.Pin(p.header)
	address := uintptr(unsafe.Pointer(p.header))
	size := unsafe.Sizeof(*p.header)
	result, _, _ = wavePrepare.Call(p.handle, address, size)
	if result == 0 {
		result, _, _ = waveWrite.Call(p.handle, address, size)
	}
	if result != 0 {
		p.stop()
		return fmt.Errorf("could not play WAV (Windows error %d)", result)
	}
	return nil
}
