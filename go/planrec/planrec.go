package planrec

import (
	"encoding/json"
	"log"
	"os"

	"github.com/prometheus/client_golang/prometheus"
)

type Plan struct {
	active bool
	needed map[string][]string
}

func MustLoad(path string) *Plan {
	if path == "" {
		return &Plan{}
	}
	data, err := os.ReadFile(path)
	if err != nil {
		log.Fatalf("planrec: %v", err)
	}
	needed := map[string][]string{}
	if err := json.Unmarshal(data, &needed); err != nil {
		log.Fatalf("planrec: %v", err)
	}
	log.Printf("planrec: plan loaded from %s with %d metric families", path, len(needed))
	return &Plan{active: true, needed: needed}
}

func (p *Plan) project(name string, labels []string) (kept []string, index []int, collect bool) {
	if !p.active {
		index = make([]int, len(labels))
		for i := range labels {
			index[i] = i
		}
		return labels, index, true
	}
	needed, ok := p.needed[name]
	if !ok {
		return nil, nil, false
	}
	want := map[string]bool{}
	for _, n := range needed {
		want[n] = true
	}
	for i, l := range labels {
		if want[l] {
			kept = append(kept, l)
			index = append(index, i)
		}
	}
	return kept, index, true
}

func pick(values []string, index []int) []string {
	out := make([]string, len(index))
	for i, j := range index {
		out[i] = values[j]
	}
	return out
}

type CounterVec struct {
	vec   *prometheus.CounterVec
	index []int
	idle  prometheus.Counter
}

func (p *Plan) NewCounterVec(opts prometheus.CounterOpts, labels []string) *CounterVec {
	kept, index, collect := p.project(opts.Name, labels)
	if !collect {
		return &CounterVec{idle: prometheus.NewCounter(opts)}
	}
	vec := prometheus.NewCounterVec(opts, kept)
	prometheus.MustRegister(vec)
	return &CounterVec{vec: vec, index: index}
}

func (c *CounterVec) WithLabelValues(values ...string) prometheus.Counter {
	if c.vec == nil {
		return c.idle
	}
	return c.vec.WithLabelValues(pick(values, c.index)...)
}

type HistogramVec struct {
	vec   *prometheus.HistogramVec
	index []int
	idle  prometheus.Histogram
}

func (p *Plan) NewHistogramVec(opts prometheus.HistogramOpts, labels []string) *HistogramVec {
	kept, index, collect := p.project(opts.Name, labels)
	if !collect {
		return &HistogramVec{idle: prometheus.NewHistogram(opts)}
	}
	vec := prometheus.NewHistogramVec(opts, kept)
	prometheus.MustRegister(vec)
	return &HistogramVec{vec: vec, index: index}
}

func (h *HistogramVec) WithLabelValues(values ...string) prometheus.Observer {
	if h.vec == nil {
		return h.idle
	}
	return h.vec.WithLabelValues(pick(values, h.index)...)
}
