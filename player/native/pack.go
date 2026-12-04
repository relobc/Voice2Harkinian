package main

import (
	"archive/zip"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

type page struct{ message, offset uint16 }
type pack struct {
	name  string
	files map[page]string
}

var wavName = regexp.MustCompile("(?i)^([0-9a-f]{4})_(0|[1-9][0-9]{0,4})[.]wav$")

func parsePage(name string) (page, bool) {
	match := wavName.FindStringSubmatch(name)
	if match == nil {
		return page{}, false
	}
	id, _ := strconv.ParseUint(match[1], 16, 16)
	offset, err := strconv.ParseUint(match[2], 10, 16)
	return page{uint16(id), uint16(offset)}, err == nil
}

func folderPack(dir string) (pack, error) {
	result := pack{filepath.Base(dir), make(map[page]string)}
	if dir == "" {
		return result, errors.New("Choose a voice pack folder.")
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		return result, err
	}
	for _, entry := range entries {
		key, ok := parsePage(entry.Name())
		if !ok || !entry.Type().IsRegular() {
			continue
		}
		if _, exists := result.files[key]; exists {
			return result, fmt.Errorf("More than one WAV for %s.", entry.Name())
		}
		path := filepath.Join(dir, entry.Name())
		if _, _, err := readWAV(path); err != nil {
			return result, fmt.Errorf("%s: %w", entry.Name(), err)
		}
		result.files[key] = path
	}
	if len(result.files) == 0 {
		return result, errors.New("No matching WAVs. Choose the folder that directly contains the dialogue WAVs.")
	}
	return result, nil
}

func installPack(zipPath, root string) (pack, error) {
	archive, err := zip.OpenReader(zipPath)
	if err != nil {
		return pack{}, err
	}
	defer archive.Close()
	if err = os.MkdirAll(root, 0700); err != nil {
		return pack{}, err
	}
	stage, err := os.MkdirTemp(root, ".install-")
	if err != nil {
		return pack{}, err
	}
	defer os.RemoveAll(stage)
	var total uint64
	seen := make(map[page]bool)
	for _, entry := range archive.File {
		name := filepath.Base(strings.ReplaceAll(entry.Name, "\\", "/"))
		key, ok := parsePage(name)
		if !ok || !entry.Mode().IsRegular() {
			continue
		}
		if seen[key] {
			return pack{}, fmt.Errorf("The ZIP contains duplicate dialogue key %s.", name)
		}
		seen[key] = true
		if entry.UncompressedSize64 > 32<<20 || total+entry.UncompressedSize64 > 2<<30 {
			return pack{}, errors.New("Voice pack exceeds the 32 MiB per clip or 2 GiB total limit.")
		}
		total += entry.UncompressedSize64
		if err := extractWAV(entry, filepath.Join(stage, strings.ToUpper(name[:4])+name[4:len(name)-4]+".wav")); err != nil {
			return pack{}, fmt.Errorf("%s: %w", name, err)
		}
	}
	if len(seen) == 0 {
		return pack{}, errors.New("The ZIP does not contain any dialogue WAVs.")
	}
	name := strings.TrimSuffix(filepath.Base(zipPath), filepath.Ext(zipPath))
	name = strings.Map(func(r rune) rune {
		if strings.ContainsRune("<>:\"/\\|?*", r) || r < 32 {
			return '_'
		}
		return r
	}, name)
	name = strings.Trim(name, " .")
	if name == "" {
		name = "Voice pack"
	}
	installed := filepath.Join(root, name+"-"+strings.TrimPrefix(filepath.Base(stage), ".install-"))
	if err = os.Rename(stage, installed); err != nil {
		return pack{}, err
	}
	return folderPack(installed)
}

func extractWAV(entry *zip.File, destination string) error {
	src, err := entry.Open()
	if err != nil {
		return err
	}
	defer src.Close()
	dst, err := os.OpenFile(destination, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	n, copyErr := io.Copy(dst, io.LimitReader(src, int64(entry.UncompressedSize64)+1))
	closeErr := dst.Close()
	if copyErr != nil {
		return copyErr
	}
	if closeErr != nil {
		return closeErr
	}
	if n != int64(entry.UncompressedSize64) {
		return errors.New("ZIP file length mismatch")
	}
	_, _, err = readWAV(destination)
	return err
}
