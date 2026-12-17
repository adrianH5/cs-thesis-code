package ops

import (
	"path/filepath"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

type fakeVec struct{}

func (fakeVec) WithLabelValues(values ...string) prometheus.Counter {
	return prometheus.NewCounter(prometheus.CounterOpts{Name: "fake"})
}

func TestRateSumAndAlertThroughSharedMemory(t *testing.T) {
	r := New(filepath.Join(t.TempDir(), "ops.shm"))
	labels := []string{"method", "path", "status"}
	all := r.AddRateSum("all", "requests", labels, nil, nil, 10*time.Second)
	errors := r.AddRateSum("errors", "requests", labels, nil, map[string]string{"status": "500"}, 10*time.Second)
	byStatus := r.AddRateSum("by_status", "requests", labels, []string{"status"}, nil, 10*time.Second)
	r.AddRatioAlert("high_errors", errors, all, 0.2)
	counter := r.Counter("requests", fakeVec{})

	start := time.Unix(1000, 0)
	r.tick(start)
	for second := 1; second <= 5; second++ {
		for i := 0; i < 8; i++ {
			counter.WithLabelValues("GET", "/a", "200").Inc()
		}
		for i := 0; i < 2; i++ {
			counter.WithLabelValues("GET", "/b", "500").Inc()
		}
		r.tick(start.Add(time.Duration(second) * time.Second))
	}

	if got := all.values[""]; got != 10 {
		t.Fatalf("all rate = %v, want 10", got)
	}
	if got := byStatus.values["500"]; got != 2 {
		t.Fatalf("status 500 rate = %v, want 2", got)
	}
	if r.alerts[0].firing {
		t.Fatalf("alert fired at ratio 0.2, want not firing")
	}

	for i := 0; i < 20; i++ {
		counter.WithLabelValues("GET", "/b", "500").Inc()
	}
	r.tick(start.Add(6 * time.Second))
	if !r.alerts[0].firing {
		t.Fatalf("alert did not fire")
	}

	updated, values, ok := Read(r.shm)
	if !ok || updated != start.Add(6*time.Second).UnixMilli() {
		t.Fatalf("shared memory read failed: ok=%v updated=%v", ok, updated)
	}
	if values["alert:high_errors|"] != 1 {
		t.Fatalf("alert flag in shared memory = %v", values["alert:high_errors|"])
	}
	if values["all|"] != all.values[""] {
		t.Fatalf("rate in shared memory = %v, want %v", values["all|"], all.values[""])
	}
}
