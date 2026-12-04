package main

import (
	"archive/zip"
	"bytes"
	"encoding/binary"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

func testWAV() []byte {
	words := new(bytes.Buffer)
	words.WriteString("RIFF")
	binary.Write(words, binary.LittleEndian, uint32(40))
	words.WriteString("WAVEfmt ")
	binary.Write(words, binary.LittleEndian, []uint32{16})
	binary.Write(words, binary.LittleEndian, []uint16{1, 1})
	binary.Write(words, binary.LittleEndian, []uint32{24000, 48000})
	binary.Write(words, binary.LittleEndian, []uint16{2, 16})
	words.WriteString("data")
	binary.Write(words, binary.LittleEndian, []uint32{4, 100})
	return words.Bytes()
}

func fixtureZIP(t *testing.T, entries map[string][]byte) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "Pack.zip")
	file, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	archive := zip.NewWriter(file)
	for name, data := range entries {
		w, err := archive.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = w.Write(data); err != nil {
			t.Fatal(err)
		}
	}
	if err = archive.Close(); err != nil {
		t.Fatal(err)
	}
	if err = file.Close(); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestInstallPack(t *testing.T) {
	root := t.TempDir()
	pack, err := installPack(fixtureZIP(t, map[string][]byte{
		"folder/073d_111.WAV": testWAV(), "README.md": []byte("Example pack"),
	}), root)
	if err != nil {
		t.Fatal(err)
	}
	if got := filepath.Base(pack.files[page{0x073d, 111}]); got != "073D_111.wav" {
		t.Fatal(got)
	}
	if _, err = installPack(fixtureZIP(t, map[string][]byte{
		"folder/073d_111.WAV": testWAV(), "nested/073D_111.wav": testWAV(),
	}), root); err == nil {
		t.Fatal("duplicate accepted")
	}
	if _, err = installPack(fixtureZIP(t, map[string][]byte{
		"073d_111.wav": []byte("broken"),
	}), root); err == nil {
		t.Fatal("invalid WAV accepted")
	}
	entries, err := os.ReadDir(root)
	if err != nil || len(entries) != 1 {
		t.Fatalf("failed installs left data: %v, %v", entries, err)
	}
}

func TestPlaybackTransitions(t *testing.T) {
	first, second, missing := page{0x073d, 111}, page{0x073d, 185}, page{0x073d, 186}
	box := func(k page) textbox { return textbox{play: 345, visible: true, text: "Synthetic", page: k} }
	paused := box(second)
	paused.paused = true
	states := []textbox{box(first), box(first), box(first), box(second), box(second), paused, paused,
		box(second), box(second), box(missing), box(missing), {}, {}, box(first), box(first)}
	files := map[page]string{first: "first", second: "second"}
	var got []string
	var player playback
	for _, s := range states {
		err := player.update(s, files, func(path string) error { got = append(got, path); return nil },
			func() { got = append(got, "stop") })
		if err != nil {
			t.Fatal(err)
		}
	}
	want := []string{"first", "stop", "second", "stop", "first"}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestTextboxKeyAndPauseItem(t *testing.T) {
	var ptr [8]byte
	const base, play = uintptr(10), uintptr(500)
	binary.LittleEndian.PutUint64(ptr[:], uint64(play))
	fields := make([]byte, 0x1aa)
	binary.LittleEndian.PutUint16(fields, 0x073d)
	binary.LittleEndian.PutUint32(fields[0x0c:], 20)
	fields[6], fields[0x1e] = 9, 0x06
	line := []byte{'H', 'e', 'y', 0xc2, 'A', 'B', 0x10}
	copy(fields[0x20:], line)
	binary.LittleEndian.PutUint16(fields[0xec:], uint16(len(line)-1))
	binary.LittleEndian.PutUint16(fields[0xe8:], 185)
	pause := make([]byte, pauseDescription-pauseState+1)
	pause[0], pause[len(pause)-1] = 1, 1
	reader := func(address uintptr, size int) ([]byte, error) {
		var data []byte
		switch address {
		case base + playPointer:
			data = ptr[:]
		case play + pauseContext + pauseState:
			data = pause
		case play + messageContext + 0x11f30:
			data = fields
		}
		if len(data) != size {
			return nil, fmt.Errorf("unexpected read")
		}
		return data, nil
	}
	box, err := readTextbox(reader, base)
	if err != nil || box != (textbox{play, true, true, true, page{0x073d, 185}, "Hey"}) {
		t.Fatalf("unexpected box %+v (%v)", box, err)
	}
}
