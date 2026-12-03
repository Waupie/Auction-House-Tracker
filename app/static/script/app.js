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
      return `${x.toFixed(2)},${y.toFixed(2)}`;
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
    line.setAttribute("points", coordinates.join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "#d7a84a");
    line.setAttribute("stroke-width", "2.5");
    chart.append(line);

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
  for (const item of data.items) {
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
