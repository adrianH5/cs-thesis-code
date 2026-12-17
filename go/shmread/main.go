package main

import (
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"syscall"
	"time"

	"thesis-code/ops"
)

func main() {
	path := os.Args[1]
	file, err := os.Open(path)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	shm, err := syscall.Mmap(int(file.Fd()), 0, ops.ShmSize, syscall.PROT_READ, syscall.MAP_SHARED)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}

	updated, values, ok := ops.Read(shm)
	out := map[string]any{"ok": ok, "updated_ms": updated, "now_ms": time.Now().UnixMilli(), "values": values}

	if len(os.Args) > 2 && os.Args[2] == "bench" {
		const n = 100000
		durations := make([]int64, n)
		for i := 0; i < n; i++ {
			start := time.Now()
			ops.Read(shm)
			durations[i] = time.Since(start).Nanoseconds()
		}
		sort.Slice(durations, func(a, b int) bool { return durations[a] < durations[b] })
		out["bench_reads"] = n
		out["read_ns_median"] = durations[n/2]
		out["read_ns_p99"] = durations[n*99/100]
		out["read_ns_max"] = durations[n-1]
	}

	json.NewEncoder(os.Stdout).Encode(out)
}
