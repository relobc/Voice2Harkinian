package main

import (
	"encoding/binary"
	"strings"
)

const (
	playPointer      = 0x13d2450
	messageContext   = 0x5390
	pauseContext     = 0x17888
	pauseState       = 0x260
	pauseDescription = 0x32d
	executableHash   = "00823187b4516617a020ac762971203ce038750d6c3cecf67fd479679b555fa9"
)

type textbox struct {
	play                       uintptr
	paused, pauseItem, visible bool
	page                       page
	text                       string
}
type identity struct {
	play uintptr
	page page
}
type memoryReader func(address uintptr, size int) ([]byte, error)

func readTextbox(read memoryReader, base uintptr) (textbox, error) {
	pointer, err := read(base+playPointer, 8)
	if err != nil {
		return textbox{}, err
	}
	play := uintptr(binary.LittleEndian.Uint64(pointer))
	box := textbox{play: play}
	if play == 0 {
		return box, nil
	}
	pause, err := read(play+pauseContext+pauseState, pauseDescription-pauseState+1)
	if err != nil {
		return box, err
	}
	box.paused = binary.LittleEndian.Uint16(pause) != 0
	fields, err := read(play+messageContext+0x11f30, 0x1aa)
	if err != nil {
		return box, err
	}
	switch fields[0x1e] {
	case 0x06, 0x08, 0x09, 0x41, 0x42:
	default:
		return box, nil
	}
	if int32(binary.LittleEndian.Uint32(fields[0x0c:])) <= 0 || binary.LittleEndian.Uint16(fields[0x1a8:]) != 0 {
		return box, nil
	}
	end := int(binary.LittleEndian.Uint16(fields[0xec:]))
	if end <= 0 || end >= 200 {
		return box, nil
	}
	box.visible = true
	box.pauseItem = fields[6] == 9 && pause[len(pause)-1] != 0
	box.page = page{binary.LittleEndian.Uint16(fields), binary.LittleEndian.Uint16(fields[0xe8:])}
	box.text = decodePage(fields[0x20 : 0x21+end])
	return box, nil
}

func collapse(data []byte) string { return strings.Join(strings.Fields(string(data)), " ") }

var buttons = []string{"A", "B", "C", "L", "R", "Z", "C-Up", "C-Down", "C-Left", "C-Right", "Z Target", "Control Pad"}

func decodePage(data []byte) string {
	result := make([]byte, 0, len(data))
	choices := false
	for i := 0; i < len(data); i++ {
		code := data[i]
		switch code {
		case 0x10, 0x12, 0x15, 0x19, 0x1a, 0x1b, 0x1d, 0xbf, 0xe0:
			return collapse(result)
		case 0x0a:
			i++
		case 0x1e, 0x1f:
			i += 2
		case 0xc2, 0xc3:
			choices = true
		default:
			if choices {
				continue
			}
			switch {
			case code == 0x11 || code == 0x13:
				result = append(result, ' ')
			case code >= 0x20 && code <= 0x7e:
				result = append(result, code)
			case code >= 0xb0 && code <= 0xbb:
				result = append(result, " ["+buttons[code-0xb0]+"] "...)
			}
		}
	}
	return ""
}

type playback struct {
	handled, active identity
	previous        textbox
	observed        bool
}

func (p *playback) silence(stop func()) {
	if p.active != (identity{}) {
		stop()
		p.active = identity{}
	}
}

func (p *playback) update(box textbox, files map[page]string, play func(string) error, stop func()) error {
	stable := p.observed && box == p.previous
	p.previous, p.observed = box, true
	id := identity{}
	if box.visible {
		id = identity{box.play, box.page}
	}
	if box.paused || box.pauseItem || p.active != id {
		p.silence(stop)
	}
	if box.paused || box.pauseItem || !stable {
		return nil
	}
	if !box.visible {
		p.handled = identity{}
		return nil
	}
	if p.handled == id {
		return nil
	}
	p.handled = id
	if path, ok := files[box.page]; ok && box.text != "" {
		if err := play(path); err != nil {
			return err
		}
		p.active = id
	}
	return nil
}
