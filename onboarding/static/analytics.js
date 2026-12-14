"use strict";
(() => {
  const form = document.getElementById("report-filters");
  const range = document.getElementById("report-range");
  function showDates() {
    for (const label of form.querySelectorAll(".date-field")) {
      label.hidden = range.value !== "custom";
      label.querySelector("input").disabled = label.hidden;
    }
  }
  range.addEventListener("change", showDates);
  showDates();
  const source = document.getElementById("report-series") || document.getElementById("report-payload");
  if (!source) return;
  const report = JSON.parse(source.textContent);
  // Previously rendered tabs can still have the original bucket payload during a rollout.
  const labels = report.labels ?? report.buckets.map(b => b.label);
  const status = document.getElementById("chart-status");
  if (!labels.length || typeof Chart === "undefined") {
    status.textContent = "Chart unavailable. Use the interval table or download the report.";
    return;
  }
  const metric = document.getElementById("chart-metric");
  const canvas = document.getElementById("trend-canvas");
  document.getElementById("trend-plot").hidden = false;
  document.getElementById("metric-control").hidden = false;
  const current = "#235dbf", prior = "#78869a";
  function series(period) {
    return report.labels ? report[period].values[metric.value]
      : report.buckets.map(b => b[period]?.values?.[metric.value] ?? null);
  }
  const datasets = [{label:"Selected period",data:series("current"),borderColor:current,fill:true,
    backgroundColor:ctx => {
      const {chartArea,ctx:brush} = ctx.chart;
      if (!chartArea) return "rgba(35,93,191,.08)";
      const fill=brush.createLinearGradient(0,chartArea.top,0,chartArea.bottom);
      fill.addColorStop(0,"rgba(35,93,191,.21)");fill.addColorStop(1,"rgba(35,93,191,.02)");
      return fill;
    }}];
  if (report.previous) datasets.push({label:"Previous period",data:series("previous"),borderColor:prior,
    borderDash:[5,4],backgroundColor:prior,fill:false});
  const chart = new Chart(canvas, {
    type:"line",data:{labels,datasets},
    options:{responsive:true,maintainAspectRatio:false,locale:"en",spanGaps:false,
      animation:matchMedia("(prefers-reduced-motion: reduce)").matches ? false : {duration:180},
      interaction:{mode:"index",intersect:false},
      elements:{line:{borderWidth:2,cubicInterpolationMode:"monotone"},point:{radius:labels.length>65?1:3,hoverRadius:6}},
      plugins:{legend:{position:"bottom",labels:{usePointStyle:true,boxWidth:9}},
        tooltip:{callbacks:{label:ctx=>{
          const i=ctx.dataIndex, period=ctx.datasetIndex===0?"current":"previous";
          const start=report.labels ? report[period].starts[i] : report.buckets[i][period].start.slice(0,16).replace("T"," ");
          const coverage=report.labels ? report[period].coverage[i] : report.buckets[i][period].coverage;
          return `${ctx.dataset.label}: ${ctx.formattedValue} (${start} UTC; ${coverage})`;
        }}}},
      scales:{x:{grid:{display:false},ticks:{maxTicksLimit:8,maxRotation:0},title:{display:true,text:"Interval start (UTC)"}},
        y:{beginAtZero:true,ticks:{precision:0},grid:{color:"#e5ebf2"},title:{display:true,text:metric.selectedOptions[0].text}}},
      onClick:(_event,items)=>{
        if (!items.length) return;
        const url=new URL(location.href);
        url.searchParams.set("bucket",items[0].index);
        url.searchParams.delete("page");
        url.hash="bucket-detail";
        location.assign(url);
      }
    }
  });
  metric.addEventListener("change",()=>{
    chart.data.datasets.forEach((s,i)=>{s.data=series(i===0?"current":"previous");});
    chart.options.scales.y.title.text=metric.selectedOptions[0].text;
    chart.update();
    const url=new URL(location.href);
    url.searchParams.set("metric",metric.value);
    history.replaceState(history.state,"",url);
    for (const input of document.querySelectorAll('input[name="metric"]')) input.value=metric.value;
    for (const link of document.querySelectorAll("[data-report-link], #intervals .pager a")) {
      const target=new URL(link.href);
      target.searchParams.set("metric",metric.value);
      link.href=target;
    }
  });
  status.textContent="Hover to inspect an interval. Select a chart point or an interval-table link to inspect contributing batches.";
})();
