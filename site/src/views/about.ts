// "How we know" (route #/about): what is measured, how well the model
// predicts a year it never saw, how per-ride risk changed over time, why
// murders are shown as context instead of modeled, and the limits.
import { backtestChart, murderChart, yearChart } from "../charts";
import { cityWeek, strongestStandouts, summary, type YearRow } from "../data";
import { esc, num, round2, whenLabel } from "../format";

function pct(x: number): string {
  return `${Math.round(x * 100)}%`;
}

export async function renderAbout(el: HTMLElement): Promise<void> {
  const s = summary;
  const [city, standout] = await Promise.all([cityWeek("all"), strongestStandouts(3)]);
  const lo = city.reduce((a, b) => (b.rate < a.rate ? b : a));
  const hi = city.reduce((a, b) => (b.rate > a.rate ? b : a));
  // Averages over blocks of hours, not the two most extreme cells of the week,
  // which would overstate the contrast.
  const avg = (rows: typeof city) => rows.reduce((a, r) => a + r.rate, 0) / Math.max(rows.length, 1);
  const lateAvg = avg(city.filter((r) => r.hour >= 1 && r.hour <= 3));
  const rushAvg = avg(city.filter((r) => r.hour >= 7 && r.hour <= 9 && r.dow >= 1 && r.dow <= 5));
  const b = s.crimes, bs = s.serious;
  const full = s.years.filter((y) => !y.partial);
  const last = full[full.length - 1];
  const pre = s.years.find((y) => y.year === 2019);
  const murderYears = s.years.filter((y) => y.murders !== undefined);
  const murderFull = murderYears.filter((y) => !y.partial);
  const avgPerBillion = murderFull.length
    ? murderFull.reduce((a, y) => a + (y.murders ?? 0), 0) / murderFull.reduce((a, y) => a + y.entries, 0) * 1e9 : 0;
  const cats = s.station_categories;
  const shapeLine = (x: typeof b, name: string) => {
    const g = x.shape_vs_additive;
    return `${name}: station-specific patterns changed the held-out score by ${g.gain >= 0 ? "+" : ""}${num(g.gain)}
      (standard error ${num(g.se)}), so the <b>${x.chosen_model === "shape" ? "station-specific" : "simpler"}</b> model is used.`;
  };

  el.innerHTML = `
  <div class="about-inner">
    <a class="close" href="#/" aria-label="Back to the map">×</a>
    <p class="eyebrow">How we know</p>
    <h1>Risk per ride, measured carefully</h1>
    <p class="lede">Every number on this site is <b>reported victim crimes per million station entries</b>, by station and
      by hour of the week, from NYPD complaint records and MTA hourly ridership. Data through ${esc(s.data_through)}.
      Rates are shown at ${b.published.rates_at_year} levels, from a model fitted on ${b.published.years[0]} to
      ${b.published.years[1]}.</p>

    <section>
      <h2>What the data say</h2>
      <ul class="findings">
        <li><b>The hour matters most.</b> Citywide, riding between 1am and 4am is about ${Math.round(lateAvg / rushAvg)}
          times riskier per ride than the weekday morning rush (7am to 10am). The riskiest single hour of the week is
          ${esc(whenLabel(hi.dow, hi.hour))}.${
          [6, 7, 8, 9, 16, 17, 18, 19].includes(lo.hour) ? ` Rush hour is the safest time to ride: crowds mean more
          crimes in total but far fewer per rider.` : ""}</li>
        <li><b>Stations differ, but less than raw counts suggest.</b> Of ${s.stations} stations, ${cats["well above"] ?? 0}
          are well above the city and ${cats["above"] ?? 0} above; ${cats["around"] ?? 0} are not clearly different;
          ${(cats["below"] ?? 0) + (cats["well below"] ?? 0)} are below. Busy hubs have many crimes because they have
          many riders.</li>
        ${b.chosen_model === "shape" && standout.length ? `<li><b>Stations have their own rhythms.</b> Beyond the city's
          pattern, some stations are clearly riskier at particular times. The clearest:
          ${standout.map((x) => `<a href="#/station/${esc(x.complex_id)}">${esc(x.station)}</a> (${esc(x.routes)}),
          ${esc(x.label)}, about ${num(x.mult, 1)} times what its overall level predicts`).join("; ")}.</li>` : ""}
        <li><b>Most of the recent rise in subway complaints is enforcement</b> (fare evasion and similar offenses), not
          crimes with victims. This site counts only crimes with victims.</li>
      </ul>
    </section>

    <section>
      <h2>Does the model predict?</h2>
      <p>We trained on ${b.train_years.join(", ")} and asked each method to predict where and when crimes would happen in
        ${b.test_year}, a year it never saw. The chart shows how much better each did than the simple citywide pattern.</p>
      <div class="chart" id="bt"></div>
      <ul>
        <li>Using each station's raw history scores far <i>worse</i> than ignoring stations altogether: small stations
          with a few unlucky years look dangerous, then regress. Partial pooling fixes this by trusting a station's own
          data only as much as its volume supports.</li>
        <li>${shapeLine(b, "All victim crimes")}</li>
        <li>${shapeLine(bs, "Serious crimes")}</li>
        <li><b>Calibration:</b> the 90% ranges for each station's ${b.test_year} total contained the real total for
          ${pct(b.station_total_coverage_90)} of stations (serious: ${pct(bs.station_total_coverage_90)}). A range that
          says 90% should be right about 90% of the time${
          Math.abs(b.station_total_coverage_90 - 0.9) <= 0.05 ? "; these are" : "; read the ranges with that in mind"}.</li>
        <li>Sampler checks passed: largest r-hat ${num(b.diagnostics.max_r_hat, 3)}, no divergent transitions.</li>
      </ul>
    </section>

    <section>
      <h2>Over time</h2>
      <p>Per-ride rates straight from the data, no model. Open dots are years in progress.</p>
      <div class="two">
        <div><h3>All victim crimes</h3><div class="chart" id="yr-all"></div></div>
        <div><h3>Serious crimes</h3><div class="chart" id="yr-serious"></div></div>
      </div>
      <p class="caveat"><b>Read recent years with care.</b> Ridership counts only people who paid or tapped in. Fare
        evasion has grown since the pandemic, so the true number of rides is higher than the count, and recent per-ride
        rates are overstated by an unknown amount.${pre && last ? ` Part of the change from 2019
        (${num(pre.rate, 1)}) to ${last.year} (${num(last.rate, 1)}) may come from riders who were not counted, not from
        more crime.` : ""}</p>
    </section>

    <section>
      <h2>Why murders are not on the map</h2>
      <p>Murder is what people fear most, and it is too rare to measure by station or hour. The subway system has had
        between ${Math.min(...murderYears.map((y) => y.murders!))} and ${Math.max(...murderYears.map((y) => y.murders!))}
        murders a year recently, against more than a billion entries a year, spread over hundreds of stations and 168
        hours of the week. Almost every station-hour would show zero, and any "murder risk" by station would be noise
        that looks like a finding.</p>
      <div class="chart" id="murders"></div>
      <p>Across these years that is about <b>${num(avgPerBillion, 1)} murders per billion entries</b>, roughly
        1 in ${round2(1e9 / Math.max(avgPerBillion, 1e-9)).toLocaleString("en-US")} entries. The serious tier on the map
        (felony assault, robbery, rape and other violent felonies) happens at the same kinds of times and places and is
        the best measurable stand-in. Counts are NYPD transit figures as reported; the latest year is so far.</p>
      <p class="sources">Sources: ${murderYears.map((y: YearRow) =>
        `<a href="${esc(y.murders_source)}" target="_blank" rel="noopener">${y.year}</a>${y.murders_note ? ` (${esc(y.murders_note)})` : ""}`).join(", ")}</p>
    </section>

    <section>
      <h2>Limits</h2>
      <ul>
        <li><b>Reported crimes only.</b> Some crimes are never reported, and reporting can differ between stations.</li>
        <li><b>Placed by NYPD records.</b> Some crimes had an unclear location and were shared between stations of the
          same name; stations that rely heavily on this are drawn see-through. A few busy Manhattan stations look safer
          than they likely are because NYPD rarely records crimes at them by name.</li>
        <li><b>Stations, not trains.</b> A crime on a moving train is recorded at a station, so no stretch of track can be
          rated.</li>
        <li><b>Per entry, not per minute.</b> Exits and transfers are not counted, and time spent waiting differs by hour.</li>
        <li><b>Few riders, big ranges.</b> At stations with few entries, one incident moves the rate a lot; their ranges
          are wide and they are drawn see-through.</li>
        <li><b>Not a prediction for you.</b> These are averages over thousands of hours. Nothing here says a station is
          dangerous or safe for any one trip.</li>
      </ul>
    </section>

    <section>
      <h2>Data and method</h2>
      <ul>
        <li>NYPD Complaint Data (historic and year to date), NYC Open Data: crimes with victims, by offense code.</li>
        <li>MTA Subway Hourly Ridership, data.ny.gov: entries per station complex per hour.</li>
        <li>Model: hierarchical Poisson regression with ridership as exposure, fitted with NUTS (PyMC and nutpie).
          Station levels are partially pooled toward the city; the weekly pattern is a smooth random walk over 168 hours.
          ${b.chosen_model === "shape" ? `For all victim crimes, each station also has its own pattern over 10 blocks of
          the week (5 parts of the day, weekday or weekend), pulled toward its borough's pattern; it is used because it
          predicted the held-out year clearly better.` : ""}${bs.chosen_model === "shape" ? "" : ` For serious crimes,
          stations share the city's weekly pattern: station-specific patterns did not predict clearly better.`}</li>
        <li>Every step is checked automatically (Pandera schemas and cross-table checks) and the pipeline stops if a check fails.</li>
      </ul>
    </section>
  </div>`;

  const width = Math.min(el.querySelector<HTMLElement>(".about-inner")!.clientWidth - 8, 760);
  el.querySelector("#bt")!.append(backtestChart(b.log_likelihood, b.chosen_model, width));
  const half = width > 620 ? (width - 24) / 2 : width;
  el.querySelector("#yr-all")!.append(yearChart(s.years, "rate", half));
  el.querySelector("#yr-serious")!.append(yearChart(s.years, "serious_rate", half));
  el.querySelector("#murders")!.append(murderChart(s.years, Math.min(width, 560)));
}
