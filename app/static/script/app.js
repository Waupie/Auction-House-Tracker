const form = document.querySelector("#search-form");
const input = document.querySelector("#query");
const button = document.querySelector("#submit");
const status = document.querySelector("#status");
const results = document.querySelector("#results");

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function gold(copper) {
  const goldCoins = Math.floor(copper / 10000);
  const silverCoins = Math.floor((copper % 10000) / 100);
  const copperCoins = copper % 100;
  return `${goldCoins}g ${silverCoins}s ${copperCoins}c`;
}

function renderHistory(item, section) {
  const wrapper = element("div", "", "history");
  wrapper.append(element("h3", "Price history (lowest unit price)"));
  if (!item.history.length) {
    wrapper.append(element("p", "History will appear after snapshots are collected.", "empty"));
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
  for (const points of groups.values()) {
    const series = element("div", "", "series");
    series.append(element(
      "h4",
      `${points[0].auction_house_name} - House ${points[0].auction_house_id} - Ruleset ${points[0].ruleset_id}`
    ));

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
    const minimum = Math.min(...prices);
    const maximum = Math.max(...prices);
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

    const line = document.createElementNS(svgNamespace, "polyline");
    line.setAttribute(
      "points",
      coordinates.map(point => `${point.x.toFixed(2)},${point.y.toFixed(2)}`).join(" ")
    );
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "#d7a84a");
    line.setAttribute("stroke-width", "2.5");
    chart.append(line);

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
      const hoverX = timeSpan
        ? Math.max(left, Math.min(right, chartPoint.x))
        : coordinates[0].x;
      let hoverY = coordinates[0].y;
      let hoverPrice = prices[0];

      for (let index = 0; index < coordinates.length - 1; index += 1) {
        const start = coordinates[index];
        const end = coordinates[index + 1];
        if (hoverX <= end.x) {
          const segmentWidth = end.x - start.x;
          const progress = segmentWidth
            ? (hoverX - start.x) / segmentWidth
            : 0;
          hoverY = start.y + (end.y - start.y) * progress;
          hoverPrice = prices[index] + (prices[index + 1] - prices[index]) * progress;
          break;
        }
        hoverY = end.y;
        hoverPrice = prices[index + 1];
      }

      const timestamp = timeSpan
        ? firstTime + ((hoverX - left) / (right - left)) * timeSpan
        : firstTime;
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
    wrapper.append(series);
  }

  wrapper.append(element(
    "p",
    "Each point is one saved auction-house snapshot; charts show up to the latest 720 observations per house.",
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
    const section = element("section", "", "item");
    const heading = element("h2", `${item.name} `);
    heading.append(element("span", `Item ID ${item.item_id}`, "item-id"));
    section.append(heading);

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
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
