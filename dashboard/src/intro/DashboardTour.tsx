// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useState } from "react";
import { Icon } from "./Icon";

const views = [
  {
    title: "Follow a citizen",
    text: "Select someone in the city to see their job, location and recorded actions. The 3D streets illustrate the layout.",
    image: "district",
    alt: "The experimental district view with Governor Vale selected and his central banking role in the inspector.",
  },
  {
    title: "Check who heard what",
    text: "Compare public news with private messages. In this run, observers can read a delivered message after three simulated days.",
    image: "vault",
    alt: "The Unsealing Vault showing public news, 47 sealed messages and 38 available to observers.",
  },
  {
    title: "Compare two futures",
    text: "Branch from a saved day, change the policy rate and compare deposits or prices. The original city stays intact.",
    image: "compare",
    alt: "Multiverse showing the day 6 checkpoint, policy rate controls and the original timeline.",
  },
];

export function DashboardTour() {
  const [selected, setSelected] = useState(0);
  const view = views[selected];
  const image = import.meta.env.BASE_URL + "intro/" + view.image + ".webp";
  return <section className="mw-inside" id="inside" aria-labelledby="mw-inside-title">
    <div className="mw-wrap">
      <div>
        <p className="mw-kicker">Inside the app</p>
        <h2 id="mw-inside-title">Follow the evidence.</h2>
        <div role="group" aria-label="Dashboard screenshots">
          {views.map(({ title, text }, index) => <button type="button" key={title}
            onClick={() => setSelected(index)} aria-pressed={selected === index} aria-controls="mw-capture">
            <strong>{title}<Icon name="arrow" size={21} /></strong>
            {selected === index && <span>{text}</span>}
          </button>)}
        </div>
      </div>
      <figure id="mw-capture" aria-live="polite">
        <a href={image} target="_blank" rel="noreferrer">
          <img src={image} alt={view.alt} loading="lazy" width="1600" height="1000" />
          <span>Scripted run · Day 6 <strong>View full size <Icon name="external" size={16} /></strong></span>
          <span className="mw-sr">Opens in a new tab</span>
        </a>
      </figure>
    </div>
  </section>;
}
