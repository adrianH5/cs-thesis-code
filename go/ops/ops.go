package ops

import (
	"encoding/binary"
	"log"
	"math"
	"os"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

const (
	ShmSize    = 8192
	headerSize = 64
	entrySize  = 96
	nameSize   = 80
)

type RateSum struct {
	name    string
	metric  string
	groupBy []int
	match   map[int]string
	window  int
	current map[string]float64
	ring    []map[string]float64
	ticks   int
	values  map[string]float64
}

type Alert struct {
	name      string
	num       *RateSum
	den       *RateSum
	threshold float64
	firing    bool
}

type Runtime struct {
	mu      sync.Mutex
	rates   []*RateSum
	alerts  []*Alert
	shm     []byte
	seq     uint64
	results *prometheus.GaugeVec
	firing  *prometheus.GaugeVec
}

type vec interface {
	WithLabelValues(values ...string) prometheus.Counter
}

type CounterVec struct {
	runtime *Runtime
	metric  string
	inner   vec
}

type handle struct {
	prometheus.Counter
	runtime *Runtime
	metric  string
	values  []string
}

func New(shmPath string) *Runtime {
	r := &Runtime{
		results: prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "dbsc_query_result"}, []string{"query", "grp"}),
		firing:  prometheus.NewGaugeVec(prometheus.GaugeOpts{Name: "dbsc_alert_firing"}, []string{"alert"}),
	}
	prometheus.MustRegister(r.results, r.firing)

	if shmPath != "" {
		file, err := os.OpenFile(shmPath, os.O_RDWR|os.O_CREATE, 0644)
		if err != nil {
			log.Fatalf("ops: %v", err)
		}
		if err := file.Truncate(ShmSize); err != nil {
			log.Fatalf("ops: %v", err)
		}
		r.shm, err = syscall.Mmap(int(file.Fd()), 0, ShmSize, syscall.PROT_READ|syscall.PROT_WRITE, syscall.MAP_SHARED)
		if err != nil {
			log.Fatalf("ops: %v", err)
		}
	}

	go func() {
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		for now := range ticker.C {
			r.tick(now)
		}
	}()

	return r
}

func (r *Runtime) Counter(metric string, inner vec) *CounterVec {
	return &CounterVec{runtime: r, metric: metric, inner: inner}
}

func (c *CounterVec) WithLabelValues(values ...string) prometheus.Counter {
	return &handle{Counter: c.inner.WithLabelValues(values...), runtime: c.runtime, metric: c.metric, values: values}
}

func (h *handle) Inc() {
	h.Counter.Inc()
	h.runtime.observe(h.metric, h.values, 1)
}

func (h *handle) Add(delta float64) {
	h.Counter.Add(delta)
	h.runtime.observe(h.metric, h.values, delta)
}

func (r *Runtime) AddRateSum(name, metric string, labels []string, groupBy []string, match map[string]string, window time.Duration) *RateSum {
	index := map[string]int{}
	for i, label := range labels {
		index[label] = i
	}
	op := &RateSum{name: name, metric: metric, match: map[int]string{}, window: int(window.Seconds()),
		current: map[string]float64{}, values: map[string]float64{}}
	for _, label := range groupBy {
		op.groupBy = append(op.groupBy, index[label])
	}
	for label, value := range match {
		op.match[index[label]] = value
	}

	r.mu.Lock()
	defer r.mu.Unlock()
	r.rates = append(r.rates, op)

	return op
}

func (r *Runtime) AddRatioAlert(name string, num, den *RateSum, threshold float64) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.alerts = append(r.alerts, &Alert{name: name, num: num, den: den, threshold: threshold})
}

func (r *Runtime) observe(metric string, values []string, delta float64) {
	r.mu.Lock()
	defer r.mu.Unlock()

	for _, op := range r.rates {
		if op.metric != metric {
			continue
		}
		matched := true
		for i, want := range op.match {
			if values[i] != want {
				matched = false
				break
			}
		}
		if !matched {
			continue
		}
		key := ""
		for n, i := range op.groupBy {
			if n > 0 {
				key += ","
			}
			key += values[i]
		}
		op.current[key] += delta
	}
}

func (op *RateSum) total() float64 {
	sum := 0.0
	for _, v := range op.values {
		sum += v
	}
	return sum
}

func (r *Runtime) tick(now time.Time) {
	r.mu.Lock()
	defer r.mu.Unlock()

	type entry struct {
		name  string
		value float64
	}
	var entries []entry

	for _, op := range r.rates {
		snapshot := make(map[string]float64, len(op.current))
		for k, v := range op.current {
			snapshot[k] = v
		}
		op.ring = append(op.ring, snapshot)
		if len(op.ring) > op.window+1 {
			op.ring = op.ring[1:]
		}
		op.ticks++
		oldest := op.ring[0]
		seconds := float64(len(op.ring) - 1)
		for k, v := range snapshot {
			rate := 0.0
			if seconds > 0 {
				rate = (v - oldest[k]) / seconds
			}
			op.values[k] = rate
			r.results.WithLabelValues(op.name, k).Set(rate)
			entries = append(entries, entry{op.name + "|" + k, rate})
		}
	}

	for _, alert := range r.alerts {
		den := alert.den.total()
		ratio := 0.0
		if den > 0 {
			ratio = alert.num.total() / den
		}
		entries = append(entries, entry{"ratio:" + alert.name + "|", ratio})
		firing := ratio > alert.threshold
		if firing && !alert.firing {
			log.Printf("ALERT_FIRED %s %d ratio=%.4f", alert.name, now.UnixMilli(), ratio)
		}
		if !firing && alert.firing {
			log.Printf("ALERT_RESOLVED %s %d", alert.name, now.UnixMilli())
		}
		alert.firing = firing
		value := 0.0
		if firing {
			value = 1
		}
		r.firing.WithLabelValues(alert.name).Set(value)
		entries = append(entries, entry{"alert:" + alert.name + "|", value})
	}

	if r.shm == nil {
		return
	}
	r.seq++
	binary.LittleEndian.PutUint64(r.shm[0:8], r.seq)
	binary.LittleEndian.PutUint64(r.shm[8:16], uint64(now.UnixMilli()))
	count := 0
	for _, e := range entries {
		offset := headerSize + count*entrySize
		if offset+entrySize > ShmSize {
			break
		}
		name := e.name
		if len(name) > nameSize {
			name = name[:nameSize]
		}
		copy(r.shm[offset:offset+nameSize], strings.Repeat("\x00", nameSize))
		copy(r.shm[offset:offset+nameSize], name)
		binary.LittleEndian.PutUint64(r.shm[offset+nameSize:offset+nameSize+8], math.Float64bits(e.value))
		count++
	}
	binary.LittleEndian.PutUint32(r.shm[16:20], uint32(count))
	r.seq++
	binary.LittleEndian.PutUint64(r.shm[0:8], r.seq)
}

func Read(shm []byte) (updatedMs int64, values map[string]float64, ok bool) {
	for attempt := 0; attempt < 100; attempt++ {
		before := binary.LittleEndian.Uint64(shm[0:8])
		if before%2 == 1 {
			continue
		}
		updatedMs = int64(binary.LittleEndian.Uint64(shm[8:16]))
		count := int(binary.LittleEndian.Uint32(shm[16:20]))
		values = make(map[string]float64, count)
		for i := 0; i < count; i++ {
			offset := headerSize + i*entrySize
			name := strings.TrimRight(string(shm[offset:offset+nameSize]), "\x00")
			values[name] = math.Float64frombits(binary.LittleEndian.Uint64(shm[offset+nameSize : offset+nameSize+8]))
		}
		if binary.LittleEndian.Uint64(shm[0:8]) == before {
			return updatedMs, values, true
		}
	}
	return 0, nil, false
}
