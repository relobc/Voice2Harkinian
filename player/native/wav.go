package main

import (
	"encoding/binary"
	"errors"
	"os"
)

type waveFormat struct {
	tag, channels      uint16
	samples, average   uint32
	align, bits, extra uint16
}

func readWAV(path string) (waveFormat, []byte, error) {
	var fmt waveFormat
	var samples []byte
	info, err := os.Stat(path)
	if err != nil {
		return fmt, nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > 32<<20 {
		return fmt, nil, errors.New("WAV must be a regular file no larger than 32 MiB")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return fmt, nil, err
	}
	if len(data) < 12 || string(data[:4]) != "RIFF" || string(data[8:12]) != "WAVE" {
		return fmt, nil, errors.New("invalid RIFF/WAV header")
	}
	end := int(binary.LittleEndian.Uint32(data[4:8])) + 8
	if end < 12 || end > len(data) {
		return fmt, nil, errors.New("truncated WAV file")
	}
	for i := 12; i+8 <= end; {
		n := int(binary.LittleEndian.Uint32(data[i+4 : i+8]))
		start := i + 8
		if n > end-start {
			return fmt, nil, errors.New("truncated WAV chunk")
		}
		chunk := data[start : start+n]
		switch string(data[i : i+4]) {
		case "fmt ":
			if n < 16 {
				return fmt, nil, errors.New("missing WAV format")
			}
			fmt = waveFormat{binary.LittleEndian.Uint16(chunk), binary.LittleEndian.Uint16(chunk[2:]),
				binary.LittleEndian.Uint32(chunk[4:]), binary.LittleEndian.Uint32(chunk[8:]),
				binary.LittleEndian.Uint16(chunk[12:]), binary.LittleEndian.Uint16(chunk[14:]), 0}
		case "data":
			samples = chunk
		}
		i = start + n + n%2
	}
	if fmt.tag != 1 || fmt.bits != 16 || (fmt.channels != 1 && fmt.channels != 2) ||
		fmt.samples < 8000 || fmt.samples > 192000 || fmt.align != fmt.channels*2 ||
		fmt.average != fmt.samples*uint32(fmt.align) || len(samples) == 0 || len(samples)%int(fmt.align) != 0 {
		return fmt, nil, errors.New("expected a nonempty mono or stereo 16-bit PCM WAV")
	}
	return fmt, samples, nil
}
