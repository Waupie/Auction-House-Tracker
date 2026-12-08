const form = document.querySelector("#search-form");
const input = document.querySelector("#query");
const button = document.querySelector("#submit");
const status = document.querySelector("#status");
const results = document.querySelector("#results");
const insightsStatus = document.querySelector("#insights-status");
const insightsResults = document.querySelector("#insights-results");
const marketHistoryStatus = document.querySelector("#market-history-status");
const marketHistoryResults = document.querySelector("#market-history-results");
const heatmapStatus = document.querySelector("#heatmap-status");
const heatmapResults = document.querySelector("#heatmap-results");
const heatmapBreadcrumb = document.querySelector("#heatmap-breadcrumb");
const heatmapMetric = document.querySelector("#heatmap-metric");
const heatmapShowUncategorized = document.querySelector(
  "#heatmap-show-uncategorized"
);
const historyRanges = [
  { id: "24h", label: "24 hours", duration: 24 * 60 * 60 * 1000 },
  { id: "7d", label: "7 days", duration: 7 * 24 * 60 * 60 * 1000 },
  { id: "1m", label: "1 month", duration: 30 * 24 * 60 * 60 * 1000 },
  { id: "3m", label: "3 months", duration: 90 * 24 * 60 * 60 * 1000 },
  { id: "1y", label: "1 year", duration: 365 * 24 * 60 * 60 * 1000 },
  { id: "all", label: "All time", duration: null }
];
const defaultHistoryRange = "7d";
const heatmapSvgNamespace = "http://www.w3.org/2000/svg";
const heatmapWidth = 1200;
const heatmapHeight = 680;
let selectedHeatmapCategory = null;
let categoryHeatmapData = null;

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function searchForItem(itemName) {
  input.value = itemName;
  form.requestSubmit();
}

function makeItemSearchable(node, itemName) {
  node.setAttribute("role", "button");
  node.setAttribute("tabindex", "0");
  node.setAttribute("aria-label", `Search for ${itemName}`);
  node.addEventListener("click", () => searchForItem(itemName));
  node.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      searchForItem(itemName);
    }
  });
}

function gold(copper) {
  const goldCoins = Math.floor(copper / 10000);
  const silverCoins = Math.floor((copper % 10000) / 100);
  const copperCoins = copper % 100;
  return `${goldCoins}g ${silverCoins}s ${copperCoins}c`;
}

function renderInsights(data) {
  insightsResults.replaceChildren();
  const patterns = data.patterns;
  if (!patterns.length) {
    insightsStatus.textContent =
      `No repeatable patterns meet the criteria yet. At least `
      + `${data.minimum_history_days} days of history and a cheaper-period `
      + `median above ${gold(data.minimum_item_price_copper)} are required.`;
    return;
  }

  insightsStatus.textContent =
    `Recurring time-of-day differences of at least `
    + `${data.minimum_price_gap_percent}%, with cheaper-period medians `
    + `above ${gold(data.minimum_item_price_copper)}.`;
  for (const pattern of patterns) {
    const card = element("article", "", "insight-card");
    makeItemSearchable(card, pattern.item_name);
    const title = element(
      "h3",
      `${pattern.item_name} (Item ID ${pattern.item_id})`
    );
    const summary = element(
      "p",
      `Typically ${pattern.gap_percent.toFixed(1)}% cheaper in ${pattern.cheaper_period} than ${pattern.pricier_period}.`,
      "insight-summary"
    );
    const details = element(
      "p",
      `Median: ${gold(Math.round(pattern.cheaper_median_price_copper))} vs ${gold(Math.round(pattern.pricier_median_price_copper))}. `
        + `${pattern.cheaper_observations} and ${pattern.pricier_observations} snapshots across `
        + `${pattern.cheaper_active_days} and ${pattern.pricier_active_days} days.`
    );
    card.append(title, summary, details);
    insightsResults.append(card);
  }
}

async function loadInsights() {
  try {
    const response = await fetch("/api/insights");
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not load price patterns.");
    renderInsights(data);
  } catch (error) {
    insightsResults.replaceChildren();
    insightsStatus.textContent = error.message;
  }
}

function heatmapValue(category, metric) {
  if (metric === "price") return category.lowest_unit_price_copper;
  if (metric === "quantity") return category.quantity;
  return category.listing_count;
}

function heatmapValueText(item, metric) {
  if (metric === "price") {
    return item.lowest_unit_price_copper === null
      ? "No priced listings"
      : gold(item.lowest_unit_price_copper);
  }
  if (metric === "quantity") {
    return `${new Intl.NumberFormat().format(item.quantity)} units`;
  }
  return `${new Intl.NumberFormat().format(item.listing_count)} listings`;
}

function heatmapColor(value, metric, minimum, maximum) {
  if (!Number.isFinite(value)) return "rgb(65, 70, 83)";
  const intensity = maximum > minimum
    ? (value - minimum) / (maximum - minimum)
    : 0.5;
  const low = metric === "price" ? [38, 132, 88] : [38, 49, 82];
  const high = metric === "price" ? [177, 57, 65] : [62, 157, 121];
  const color = low.map((channel, index) =>
    Math.round(channel + (high[index] - channel) * intensity)
  );
  return `rgb(${color[0]}, ${color[1]}, ${color[2]})`;
}

function heatmapItemTitle(category, item) {
  const price = item.lowest_unit_price_copper === null
    ? "No priced listings"
    : `Lowest unit price: ${gold(item.lowest_unit_price_copper)}`;
  return `${category} > ${item.name} (Item ID ${item.item_id})\n`
    + `${price}\n`
    + `Quantity: ${new Intl.NumberFormat().format(item.quantity)}\n`
    + `Listings: ${new Intl.NumberFormat().format(item.listing_count)}`;
}

function layoutTreemap(entries, x, y, width, height) {
  if (!entries.length || width <= 0 || height <= 0) return [];
  const sortedEntries = [...entries].sort(
    (left, right) => right.quantity - left.quantity
  );
  if (sortedEntries.length === 1) {
    return [{ entry: sortedEntries[0], x, y, width, height }];
  }

  const weights = sortedEntries.map(entry => Math.max(entry.quantity, 1));
  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0);
  let splitIndex = 0;
  let firstWeight = weights[0];
  while (
    splitIndex < sortedEntries.length - 2
    && firstWeight < totalWeight / 2
  ) {
    splitIndex += 1;
    firstWeight += weights[splitIndex];
  }

  const firstEntries = sortedEntries.slice(0, splitIndex + 1);
  const secondEntries = sortedEntries.slice(splitIndex + 1);
  const ratio = firstWeight / totalWeight;
  if (width >= height) {
    const firstWidth = width * ratio;
    return [
      ...layoutTreemap(firstEntries, x, y, firstWidth, height),
      ...layoutTreemap(
        secondEntries, x + firstWidth, y, width - firstWidth, height
      )
    ];
  }
  const firstHeight = height * ratio;
  return [
    ...layoutTreemap(firstEntries, x, y, width, firstHeight),
    ...layoutTreemap(
      secondEntries, x, y + firstHeight, width, height - firstHeight
    )
  ];
}

function fitTreemapLabel(text, width, fontSize) {
  const maxCharacters = Math.floor((width - 10) / (fontSize * 0.58));
  if (maxCharacters < 1) return "";
  return text.length > maxCharacters
    ? `${text.slice(0, Math.max(1, maxCharacters - 3))}...`
    : text;
}

function svgElement(tag, attributes = {}) {
  const node = document.createElementNS(heatmapSvgNamespace, tag);
  for (const [name, value] of Object.entries(attributes)) {
    node.setAttribute(name, String(value));
  }
  return node;
}

function addItemTile(svg, categoryName, item, bounds, metric, minimum, maximum) {
  const group = svgElement("g", { class: "treemap-item" });
  makeItemSearchable(group, item.name);
  const rect = svgElement("rect", {
    x: bounds.x + 1,
    y: bounds.y + 1,
    width: Math.max(0, bounds.width - 2),
    height: Math.max(0, bounds.height - 2),
    fill: heatmapColor(heatmapValue(item, metric), metric, minimum, maximum)
  });
  const title = svgElement("title");
  title.textContent =
    `${heatmapItemTitle(categoryName, item)}\nClick to search for this item.`;
  rect.append(title);
  group.append(rect);

  if (bounds.width > 62 && bounds.height > 25) {
    const label = svgElement("text", {
      x: bounds.x + 6,
      y: bounds.y + 16,
      class: "treemap-item-label"
    });
    label.textContent = fitTreemapLabel(item.name, bounds.width, 12);
    group.append(label);
    if (bounds.width > 85 && bounds.height > 42) {
      const value = svgElement("text", {
        x: bounds.x + 6,
        y: bounds.y + 32,
        class: "treemap-item-value"
      });
      value.textContent = fitTreemapLabel(
        heatmapValueText(item, metric), bounds.width, 11
      );
      group.append(value);
    }
  }
  svg.append(group);
}

function drawItemTreemap(svg, category, metric) {
  const values = category.items
    .map(item => heatmapValue(item, metric))
    .filter(Number.isFinite);
  const minimum = values.length ? Math.min(...values) : 0;
  const maximum = values.length ? Math.max(...values) : 0;
  for (const bounds of layoutTreemap(
    category.items, 2, 2, heatmapWidth - 4, heatmapHeight - 4
  )) {
    addItemTile(
      svg, category.name, bounds.entry, bounds, metric, minimum, maximum
    );
  }
}

function drawCategoryTreemap(svg, categories, metric) {
  const values = categories
    .map(category => heatmapValue(category, metric))
    .filter(Number.isFinite);
  const minimum = values.length ? Math.min(...values) : 0;
  const maximum = values.length ? Math.max(...values) : 0;
  for (const bounds of layoutTreemap(
    categories, 2, 2, heatmapWidth - 4, heatmapHeight - 4
  )) {
    const category = bounds.entry;
    const group = svgElement("g", { class: "treemap-category" });
    const background = svgElement("rect", {
      x: bounds.x + 1,
      y: bounds.y + 1,
      width: Math.max(0, bounds.width - 2),
      height: Math.max(0, bounds.height - 2),
      fill: "#202531"
    });
    group.append(background);

    const headerHeight = Math.min(25, bounds.height);
    const header = svgElement("rect", {
      x: bounds.x + 1,
      y: bounds.y + 1,
      width: Math.max(0, bounds.width - 2),
      height: Math.max(0, headerHeight - 1),
      fill: heatmapColor(heatmapValue(category, metric), metric, minimum, maximum),
      tabindex: 0,
      role: "button",
      "aria-label": `Open ${category.name} category`
    });
    const categoryTitle = svgElement("title");
    categoryTitle.textContent =
      `${category.name}: ${heatmapValueText(category, metric)} `
      + `(${new Intl.NumberFormat().format(category.items.length)} item types)`;
    header.append(categoryTitle);
    group.append(header);
    if (bounds.width > 65 && headerHeight > 17) {
      const label = svgElement("text", {
        x: bounds.x + 7,
        y: bounds.y + 17,
        class: "treemap-category-label"
      });
      label.textContent = fitTreemapLabel(category.name, bounds.width, 13);
      group.append(label);
    }
    svg.append(group);

    const openCategory = () => {
      selectedHeatmapCategory = category.name;
      renderCategoryHeatmap(categoryHeatmapData);
    };
    header.addEventListener("click", openCategory);
    header.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openCategory();
      }
    });

    const itemTop = bounds.y + headerHeight;
    const itemHeight = bounds.height - headerHeight;
    for (const itemBounds of layoutTreemap(
      category.items,
      bounds.x + 2,
      itemTop,
      bounds.width - 4,
      itemHeight
    )) {
      addItemTile(
        svg, category.name, itemBounds.entry, itemBounds,
        metric, minimum, maximum
      );
    }
  }
}

function renderHeatmapBreadcrumb(categoryName) {
  heatmapBreadcrumb.replaceChildren();
  if (!categoryName) {
    heatmapBreadcrumb.textContent = "All categories";
    return;
  }
  const allButton = element("button", "All");
  allButton.addEventListener("click", () => {
    selectedHeatmapCategory = null;
    renderCategoryHeatmap(categoryHeatmapData);
  });
  heatmapBreadcrumb.append(allButton, element("span", ` > ${categoryName}`));
}

function renderCategoryHeatmap(data) {
  categoryHeatmapData = data;
  heatmapResults.replaceChildren();
  if (!data.categories.length) {
    selectedHeatmapCategory = null;
    renderHeatmapBreadcrumb(null);
    heatmapStatus.textContent =
      `No active listings above ${gold(data.minimum_unit_price_copper)} `
      + "were found in the latest snapshot.";
    return;
  }

  const category = data.categories.find(
    entry => entry.name === selectedHeatmapCategory
  );
  if (selectedHeatmapCategory && !category) selectedHeatmapCategory = null;
  renderHeatmapBreadcrumb(selectedHeatmapCategory);
  const svg = svgElement("svg", {
    viewBox: `0 0 ${heatmapWidth} ${heatmapHeight}`,
    role: "img",
    "aria-label": "Auction House category treemap"
  });
  if (selectedHeatmapCategory && category) {
    drawItemTreemap(svg, category, data.metric);
  } else {
    drawCategoryTreemap(svg, data.categories, data.metric);
  }
  heatmapResults.append(svg);

  const snapshotTime = data.captured_at
    ? new Date(data.captured_at).toLocaleString()
    : "unknown time";
  heatmapStatus.textContent =
    `${data.metric_label} | latest snapshot: ${snapshotTime}.`
    + ` Only items with a lowest unit price above `
    + `${gold(data.minimum_unit_price_copper)} are shown.`
    + (data.pending_item_count
      ? ` Category lookup is still pending for ${data.pending_item_count} item(s).`
      : "");
}

async function loadCategoryHeatmap() {
  heatmapMetric.disabled = true;
  try {
    const response = await fetch(
      `/api/category-heatmap?metric=${encodeURIComponent(heatmapMetric.value)}`
      + `&show_uncategorized=${heatmapShowUncategorized.checked}`
    );
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not load category data.");
    renderCategoryHeatmap(data);
  } catch (error) {
    heatmapResults.replaceChildren();
    heatmapStatus.textContent = error.message;
  } finally {
    heatmapMetric.disabled = false;
  }
}

heatmapMetric.addEventListener("change", loadCategoryHeatmap);
heatmapShowUncategorized.addEventListener("change", loadCategoryHeatmap);

function chartBoundaryUnit(rangeId, timeSpan) {
  if (rangeId === "24h" || rangeId === "7d") return "day";
  if (rangeId === "1m") return "week";
  if (rangeId === "3m" || rangeId === "1y") return "month";
  return timeSpan > 3 * 365 * 24 * 60 * 60 * 1000 ? "year" : "month";
}

function nextCalendarBoundary(date, unit) {
  if (unit === "day") date.setDate(date.getDate() + 1);
  if (unit === "week") date.setDate(date.getDate() + 7);
  if (unit === "month") date.setMonth(date.getMonth() + 1, 1);
  if (unit === "year") date.setFullYear(date.getFullYear() + 1, 0, 1);
}

function chartBoundaryDates(firstTime, lastTime, unit) {
  if (lastTime <= firstTime) return [];

  const date = new Date(firstTime);
  date.setHours(0, 0, 0, 0);
  if (unit === "week") {
    date.setDate(date.getDate() - ((date.getDay() + 6) % 7));
  } else if (unit === "month") {
    date.setDate(1);
  } else if (unit === "year") {
    date.setMonth(0, 1);
  }

  while (date.getTime() <= firstTime) nextCalendarBoundary(date, unit);
  const boundaries = [];
  while (date.getTime() < lastTime) {
    boundaries.push(date.getTime());
    nextCalendarBoundary(date, unit);
  }
  return boundaries;
}

function appendChartTimeBoundaries(chart, rangeId, firstTime, lastTime, left, right, top, bottom) {
  const timeSpan = lastTime - firstTime;
  const unit = chartBoundaryUnit(rangeId, timeSpan);
  const includeYear = timeSpan > 365 * 24 * 60 * 60 * 1000;
  for (const timestamp of chartBoundaryDates(firstTime, lastTime, unit)) {
    const x = left + ((timestamp - firstTime) / timeSpan) * (right - left);
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", String(x));
    line.setAttribute("x2", String(x));
    line.setAttribute("y1", String(top));
    line.setAttribute("y2", String(bottom));
    line.setAttribute("class", "chart-time-boundary");
    chart.append(line);

    const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
    label.setAttribute("x", String(x));
    label.setAttribute("y", String(bottom + 15));
    label.setAttribute("text-anchor", "middle");
    label.setAttribute("class", "chart-time-label");
    const date = new Date(timestamp);
    if (unit === "day" || unit === "week") {
      label.textContent = date.toLocaleDateString(undefined, {
        month: "short",
        day: "numeric"
      });
    } else if (unit === "month") {
      label.textContent = date.toLocaleDateString(
        undefined,
        includeYear ? { month: "short", year: "2-digit" } : { month: "short" }
      );
    } else {
      label.textContent = String(date.getFullYear());
    }
    chart.append(label);
  }
}

function renderMarketHistory(data) {
  marketHistoryResults.replaceChildren();
  const controls = element("div", "", "chart-ranges");
  for (const range of historyRanges) {
    const control = element("button", range.label);
    control.type = "button";
    control.setAttribute("aria-pressed", String(range.id === data.range));
    control.addEventListener("click", () => loadMarketHistory(range.id));
    controls.append(control);
  }
  marketHistoryResults.append(controls);

  if (!data.history.length) {
    marketHistoryStatus.textContent =
      "No auction market history has been recorded for this range.";
    return;
  }

  marketHistoryStatus.textContent =
    `Estimated market value from ${data.history.length} saved snapshots.`;
  const chart = document.createElementNS(heatmapSvgNamespace, "svg");
  chart.setAttribute("class", "chart");
  chart.setAttribute("viewBox", "0 0 760 220");
  chart.setAttribute("role", "img");
  chart.setAttribute("aria-label", "Estimated total Auction House inventory value");

  const left = 78;
  const right = 744;
  const top = 18;
  const bottom = 178;
  const values = data.history.map(point => point.estimated_value_copper);
  const timestamps = data.history.map(
    point => new Date(point.captured_at).getTime()
  );
  const minimum = values.reduce((lowest, value) => Math.min(lowest, value), Infinity);
  const maximum = values.reduce((highest, value) => Math.max(highest, value), -Infinity);
  const padding = Math.max((maximum - minimum) * 0.08, maximum * 0.02, 1);
  const low = Math.max(0, minimum - padding);
  const high = maximum + padding;
  const firstTime = timestamps[0];
  const lastTime = timestamps[timestamps.length - 1];
  const timeSpan = lastTime - firstTime;
  const ySpan = high - low;
  const coordinates = data.history.map((point, index) => {
    const x = timeSpan
      ? left + ((timestamps[index] - firstTime) / timeSpan) * (right - left)
      : (left + right) / 2;
    const y = bottom
      - ((point.estimated_value_copper - low) / ySpan) * (bottom - top);
    return { x, y };
  });

  for (const [value, y] of [[high, top], [low, bottom]]) {
    const grid = document.createElementNS(heatmapSvgNamespace, "line");
    grid.setAttribute("x1", String(left));
    grid.setAttribute("x2", String(right));
    grid.setAttribute("y1", String(y));
    grid.setAttribute("y2", String(y));
    grid.setAttribute("class", "chart-grid");
    chart.append(grid);

    const label = document.createElementNS(heatmapSvgNamespace, "text");
    label.setAttribute("x", "4");
    label.setAttribute("y", String(y + 4));
    label.setAttribute("class", "chart-label");
    label.textContent = gold(Math.round(value));
    chart.append(label);
  }

  appendChartTimeBoundaries(
    chart, data.range, firstTime, lastTime, left, right, top, bottom
  );

  const line = document.createElementNS(heatmapSvgNamespace, "polyline");
  line.setAttribute(
    "points",
    coordinates.map(point => `${point.x.toFixed(2)},${point.y.toFixed(2)}`).join(" ")
  );
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "#d7a84a");
  line.setAttribute("stroke-width", "2.5");
  chart.append(line);

  for (const [index, point] of coordinates.entries()) {
    const marker = document.createElementNS(heatmapSvgNamespace, "circle");
    marker.setAttribute("cx", String(point.x));
    marker.setAttribute("cy", String(point.y));
    marker.setAttribute("r", "3");
    marker.setAttribute("class", "chart-point");
    const title = document.createElementNS(heatmapSvgNamespace, "title");
    title.textContent =
      `${new Date(timestamps[index]).toLocaleString()} - `
      + `${gold(values[index])} (${data.history[index].item_count} item types)`;
    marker.append(title);
    chart.append(marker);
  }
  marketHistoryResults.append(chart);
}

async function loadMarketHistory(range = defaultHistoryRange) {
  marketHistoryStatus.textContent = "Loading market history...";
  try {
    const response = await fetch(
      `/api/market-history?range=${encodeURIComponent(range)}`
    );
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.detail || "Could not load market history.");
    }
    renderMarketHistory(data);
  } catch (error) {
    marketHistoryResults.replaceChildren();
    marketHistoryStatus.textContent = error.message;
  }
}

function renderRangeButtons(item, section, selectedRange) {
  const controls = element("div", "", "chart-ranges");
  for (const range of historyRanges) {
    const control = element("button", range.label);
    control.type = "button";
    control.setAttribute("aria-pressed", String(range.id === selectedRange));
    control.addEventListener("click", async () => {
      if (item.historyRange === range.id) return;
      controls.querySelectorAll("button").forEach(button => {
        button.disabled = true;
      });
      try {
        const response = await fetch(
          `/api/history/${item.item_id}?range=${encodeURIComponent(range.id)}`
        );
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "History request failed.");
        item.history = data.history;
        item.historyRange = range.id;
        status.textContent = "";
        renderHistory(item, section, range.id);
      } catch (error) {
        status.textContent = `Could not load price history: ${error.message}`;
        controls.querySelectorAll("button").forEach(button => {
          button.disabled = false;
        });
      }
    });
    controls.append(control);
  }
  return controls;
}

function renderHistory(item, section, selectedRange = defaultHistoryRange) {
  const previousWrapper = section.querySelector(".history");
  if (previousWrapper) previousWrapper.remove();

  const wrapper = element("div", "", "history");
  wrapper.append(element("h3", "Price history (lowest unit price)"));
  if (!item.history.length) {
    wrapper.append(element("p", "History will appear after snapshots are collected.", "empty"));
    wrapper.append(renderRangeButtons(item, section, selectedRange));
    section.append(wrapper);
    return;
  }

  const groups = new Map();
  for (const point of item.history) {
    const key = `${point.ruleset_id}:${point.auction_house_id}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(point);
  }

  const svgNamespace = "http://www.w3.org/2000/svg";
  const range = historyRanges.find(option => option.id === selectedRange);
  const cutoff = range.duration === null ? null : Date.now() - range.duration;
  for (const allPoints of groups.values()) {
    const points = allPoints.filter(point =>
      cutoff === null || new Date(point.captured_at).getTime() >= cutoff
    );
    const series = element("div", "", "series");
    series.append(element(
      "h4",
      `${allPoints[0].auction_house_name} - House ${allPoints[0].auction_house_id} - Ruleset ${allPoints[0].ruleset_id}`
    ));
    if (!points.length) {
      series.append(element("p", "No snapshots were collected in this period.", "empty"));
      series.append(renderRangeButtons(item, section, selectedRange));
      wrapper.append(series);
      continue;
    }

    const chart = document.createElementNS(svgNamespace, "svg");
    chart.setAttribute("class", "chart");
    chart.setAttribute("viewBox", "0 0 760 220");
    chart.setAttribute("role", "img");
    chart.setAttribute(
      "aria-label",
      `Lowest price per item for ${item.name} at ${points[0].auction_house_name}`
    );

    const left = 78;
    const right = 744;
    const top = 18;
    const bottom = 178;
    const prices = points.map(point => point.min_unit_price_copper);
    const timestamps = points.map(point => new Date(point.captured_at).getTime());
    const minimum = prices.reduce((lowest, price) => Math.min(lowest, price), Infinity);
    const maximum = prices.reduce((highest, price) => Math.max(highest, price), -Infinity);
    const padding = Math.max((maximum - minimum) * 0.08, maximum * 0.02, 1);
    const low = Math.max(0, minimum - padding);
    const high = maximum + padding;
    const firstTime = timestamps[0];
    const lastTime = timestamps[timestamps.length - 1];
    const timeSpan = lastTime - firstTime;
    const ySpan = high - low;
    const coordinates = points.map((point, index) => {
      const x = timeSpan ? left + ((timestamps[index] - firstTime) / timeSpan) * (right - left) : (left + right) / 2;
      const y = bottom - ((point.min_unit_price_copper - low) / ySpan) * (bottom - top);
      return { x, y };
    });

    for (const [price, y] of [[high, top], [low, bottom]]) {
      const grid = document.createElementNS(svgNamespace, "line");
      grid.setAttribute("x1", String(left));
      grid.setAttribute("x2", String(right));
      grid.setAttribute("y1", String(y));
      grid.setAttribute("y2", String(y));
      grid.setAttribute("class", "chart-grid");
      chart.append(grid);

      const label = document.createElementNS(svgNamespace, "text");
      label.setAttribute("x", "4");
      label.setAttribute("y", String(y + 4));
      label.setAttribute("class", "chart-label");
      label.textContent = gold(Math.round(price));
      chart.append(label);
    }

    appendChartTimeBoundaries(
      chart, selectedRange, firstTime, lastTime, left, right, top, bottom
    );

    const line = document.createElementNS(svgNamespace, "polyline");
    line.setAttribute(
      "points",
      coordinates.map(point => `${point.x.toFixed(2)},${point.y.toFixed(2)}`).join(" ")
    );
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "#d7a84a");
    line.setAttribute("stroke-width", "2.5");
    chart.append(line);

    for (const [index, point] of coordinates.entries()) {
      const marker = document.createElementNS(svgNamespace, "circle");
      marker.setAttribute("cx", String(point.x));
      marker.setAttribute("cy", String(point.y));
      marker.setAttribute("r", "3");
      marker.setAttribute("class", "chart-point");
      const title = document.createElementNS(svgNamespace, "title");
      title.textContent = `${new Date(timestamps[index]).toLocaleString()} - ${gold(prices[index])}`;
      marker.append(title);
      chart.append(marker);
    }

    const hoverArea = document.createElementNS(svgNamespace, "rect");
    hoverArea.setAttribute("x", String(left));
    hoverArea.setAttribute("y", String(top));
    hoverArea.setAttribute("width", String(right - left));
    hoverArea.setAttribute("height", String(bottom - top));
    hoverArea.setAttribute("fill", "transparent");
    hoverArea.setAttribute("pointer-events", "all");
    chart.append(hoverArea);

    const hoverIndicator = document.createElementNS(svgNamespace, "g");
    hoverIndicator.setAttribute("visibility", "hidden");
    hoverIndicator.setAttribute("pointer-events", "none");

    const hoverGuide = document.createElementNS(svgNamespace, "line");
    hoverGuide.setAttribute("y1", String(top));
    hoverGuide.setAttribute("y2", String(bottom));
    hoverGuide.setAttribute("stroke", "#a7adbb");
    hoverGuide.setAttribute("stroke-dasharray", "4 4");
    hoverIndicator.append(hoverGuide);

    const hoverPoint = document.createElementNS(svgNamespace, "circle");
    hoverPoint.setAttribute("r", "4");
    hoverPoint.setAttribute("fill", "#f0c768");
    hoverIndicator.append(hoverPoint);

    const tooltipWidth = 240;
    const tooltipBackground = document.createElementNS(svgNamespace, "rect");
    tooltipBackground.setAttribute("width", String(tooltipWidth));
    tooltipBackground.setAttribute("height", "42");
    tooltipBackground.setAttribute("rx", "4");
    tooltipBackground.setAttribute("fill", "#242833");
    tooltipBackground.setAttribute("stroke", "#414653");
    hoverIndicator.append(tooltipBackground);

    const tooltipTime = document.createElementNS(svgNamespace, "text");
    tooltipTime.setAttribute("y", String(top + 15));
    tooltipTime.setAttribute("class", "chart-tooltip");
    hoverIndicator.append(tooltipTime);

    const tooltipPrice = document.createElementNS(svgNamespace, "text");
    tooltipPrice.setAttribute("y", String(top + 33));
    tooltipPrice.setAttribute("class", "chart-tooltip-price");
    hoverIndicator.append(tooltipPrice);
    chart.append(hoverIndicator);

    chart.addEventListener("pointermove", event => {
      const screenTransform = chart.getScreenCTM();
      if (!screenTransform) return;

      const pointer = chart.createSVGPoint();
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      const chartPoint = pointer.matrixTransform(screenTransform.inverse());
      let nearestIndex = 0;
      for (let index = 1; index < coordinates.length; index += 1) {
        if (
          Math.abs(coordinates[index].x - chartPoint.x) <
          Math.abs(coordinates[nearestIndex].x - chartPoint.x)
        ) {
          nearestIndex = index;
        }
      }
      const hoverX = coordinates[nearestIndex].x;
      const hoverY = coordinates[nearestIndex].y;
      const hoverPrice = prices[nearestIndex];
      const timestamp = timestamps[nearestIndex];
      const desiredTooltipX = hoverX > (left + right) / 2
        ? hoverX - tooltipWidth - 12
        : hoverX + 12;
      const tooltipX = Math.max(8, Math.min(760 - tooltipWidth - 8, desiredTooltipX));

      hoverGuide.setAttribute("x1", String(hoverX));
      hoverGuide.setAttribute("x2", String(hoverX));
      hoverPoint.setAttribute("cx", String(hoverX));
      hoverPoint.setAttribute("cy", String(hoverY));
      tooltipBackground.setAttribute("x", String(tooltipX));
      tooltipBackground.setAttribute("y", String(top));
      tooltipTime.setAttribute("x", String(tooltipX + 8));
      tooltipTime.textContent = new Date(timestamp).toLocaleString();
      tooltipPrice.setAttribute("x", String(tooltipX + 8));
      tooltipPrice.textContent = `Price: ${gold(Math.round(hoverPrice))}`;
      hoverIndicator.setAttribute("visibility", "visible");
    });

    chart.addEventListener("pointerleave", () => {
      hoverIndicator.setAttribute("visibility", "hidden");
    });

    for (const [timestamp, x, anchor] of [
      [firstTime, left, "start"],
      [lastTime, right, "end"]
    ]) {
      const label = document.createElementNS(svgNamespace, "text");
      label.setAttribute("x", String(x));
      label.setAttribute("y", "207");
      label.setAttribute("text-anchor", anchor);
      label.setAttribute("class", "chart-label");
      label.textContent = new Date(timestamp).toLocaleString();
      chart.append(label);
    }
    series.append(chart);
    series.append(renderRangeButtons(item, section, selectedRange));
    wrapper.append(series);
  }

  wrapper.append(element(
    "p",
    "Each point is one saved snapshot. Choose a rolling time range; All time includes every saved observation.",
    "muted"
  ));
  section.append(wrapper);
}

function render(data) {
  results.replaceChildren();
  if (!data.items.length) {
    status.textContent = "No matching item names found.";
    return;
  }

  status.textContent = "";
  const items = [...data.items].sort(
    (left, right) =>
      Number(left.listings.length === 0) - Number(right.listings.length === 0)
  );
  for (const item of items) {
    item.historyRange = defaultHistoryRange;
    const section = element("section", "", "item");
    const itemHeader = element("div", "", "item-header");
    if (item.image_url) {
      const image = document.createElement("img");
      image.className = "item-icon";
      image.src = item.image_url;
      image.alt = `${item.name} icon`;
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove(), { once: true });
      itemHeader.append(image);
    }
    const heading = element("h2", `${item.name} `);
    heading.append(element("span", `Item ID ${item.item_id}`, "item-id"));
    itemHeader.append(heading);
    section.append(itemHeader);

    if (!item.listings.length) {
      section.append(element("p", "No Alliance listings on the PvP ruleset in the latest snapshot.", "empty"));
    } else {
      const wrapper = element("div", "", "table-wrap");
      const table = document.createElement("table");
      const head = document.createElement("thead");
      const header = document.createElement("tr");
      for (const title of ["Cheapest unit price", "Stack", "Total buyout", "Snapshot"]) {
        header.append(element("th", title));
      }
      head.append(header);
      table.append(head);

      const body = document.createElement("tbody");
      for (const listing of item.listings) {
        const row = document.createElement("tr");
        row.append(element("td", gold(listing.unit_price_copper), "price"));
        row.append(element("td", String(listing.quantity)));
        row.append(element("td", gold(listing.buyout_copper), "price"));
        row.append(element("td", new Date(listing.captured_at).toLocaleString()));
        body.append(row);
      }
      table.append(body);
      wrapper.append(table);
      section.append(wrapper);
    }
    renderHistory(item, section);
    results.append(section);
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  button.disabled = true;
  status.textContent = "Searching...";
  results.replaceChildren();
  try {
    const response = await fetch(`/api/search?q=${encodeURIComponent(input.value.trim())}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Search failed.");
    render(data);
    await loadCategoryHeatmap();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

loadInsights();
loadMarketHistory();
loadCategoryHeatmap();
