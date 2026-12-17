package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

type query struct {
	Name    string `json:"name"`
	PromQL  string `json:"promql"`
	SQL     string `json:"sql"`
	Merge   string `json:"merge"`
	Targets []int  `json:"targets"`
}

type job struct {
	Prepared   bool     `json:"prepared"`
	Prometheus string   `json:"prometheus"`
	Runs       int      `json:"runs"`
	Hosts      []string `json:"hosts"`
	Queries    []query  `json:"queries"`
}

type hostResult struct {
	Rows  [][]any `json:"rows"`
	Error string  `json:"error"`
}

type result struct {
	Name             string    `json:"query"`
	Targets          int       `json:"targets"`
	DbscMs           []float64 `json:"dbsc_ms"`
	PrometheusMs     []float64 `json:"prometheus_ms"`
	SeriesDbsc       int       `json:"series_dbsc"`
	SeriesPrometheus int       `json:"series_prometheus"`
	Error            string    `json:"error,omitempty"`
}

var client = &http.Client{
	Timeout:   60 * time.Second,
	Transport: &http.Transport{MaxIdleConns: 256, MaxIdleConnsPerHost: 8, IdleConnTimeout: 5 * time.Minute},
}

func runDbsc(hosts []string, q query, sql string, path string) (int, error) {
	results := make([]hostResult, len(q.Targets))
	errs := make([]error, len(q.Targets))
	var wg sync.WaitGroup
	for i, target := range q.Targets {
		wg.Add(1)
		go func(i int, address string) {
			defer wg.Done()
			res, err := client.Post("http://"+address+path, "text/plain", strings.NewReader(sql))
			if err != nil {
				errs[i] = err
				return
			}
			defer res.Body.Close()
			errs[i] = json.NewDecoder(res.Body).Decode(&results[i])
		}(i, hosts[target])
	}
	wg.Wait()

	merged := map[string]float64{}
	for i, part := range results {
		if errs[i] != nil {
			return 0, errs[i]
		}
		if part.Error != "" {
			return 0, fmt.Errorf("%s", part.Error)
		}
		for _, row := range part.Rows {
			key := fmt.Sprint(row[:len(row)-1]...)
			value, _ := row[len(row)-1].(float64)
			if q.Merge == "sum" {
				merged[key] += value
			} else {
				merged[key] = value
			}
		}
	}

	return len(merged), nil
}

func runPrometheus(base string, promql string, t float64) (int, error) {
	params := url.Values{"query": {promql}, "time": {strconv.FormatFloat(t, 'f', 3, 64)}}
	res, err := client.Get(base + "/api/v1/query?" + params.Encode())
	if err != nil {
		return 0, err
	}
	defer res.Body.Close()

	var body struct {
		Data struct {
			Result []json.RawMessage `json:"result"`
		} `json:"data"`
	}
	raw, err := io.ReadAll(res.Body)
	if err != nil {
		return 0, err
	}
	if err := json.Unmarshal(raw, &body); err != nil {
		return 0, err
	}

	return len(body.Data.Result), nil
}

func main() {
	data, err := os.ReadFile(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	var j job
	if err := json.Unmarshal(data, &j); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}

	var out []result
	for _, q := range j.Queries {
		r := result{Name: q.Name, Targets: len(q.Targets)}
		for run := 0; run <= j.Runs; run++ {
			now := time.Now()
			sql := strings.ReplaceAll(q.SQL, "$t", strconv.FormatInt(now.UnixMilli(), 10))
			path := "/query"
			if j.Prepared {
				sql = strings.ReplaceAll(q.SQL, "$t", "$1")
				path = "/query?t=" + strconv.FormatInt(now.UnixMilli(), 10)
			}

			start := time.Now()
			series, err := runDbsc(j.Hosts, q, sql, path)
			dbsc := float64(time.Since(start).Microseconds()) / 1000
			if err != nil {
				r.Error = err.Error()
			}

			start = time.Now()
			promSeries, err := runPrometheus(j.Prometheus, q.PromQL, float64(now.UnixMilli())/1000)
			prom := float64(time.Since(start).Microseconds()) / 1000
			if err != nil {
				r.Error = err.Error()
			}

			if run > 0 {
				r.DbscMs = append(r.DbscMs, dbsc)
				r.PrometheusMs = append(r.PrometheusMs, prom)
			}
			r.SeriesDbsc, r.SeriesPrometheus = series, promSeries
		}
		out = append(out, r)
	}

	json.NewEncoder(os.Stdout).Encode(out)
}
