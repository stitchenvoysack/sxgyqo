// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { BankExample } from "./BankExample";
import { DashboardTour } from "./DashboardTour";
import { Icon } from "./Icon";
import { Quickstart } from "./Quickstart";
import logo from "./manyworld.svg";
import "./welcome.css";

const repo = "https://github.com/manyai-labs/manyworld";
const handbook = repo + "/blob/main/docs/README.md";

const residents = [
  {
    name: "Mina", job: "Baker", location: "Waterfront bakery",
    question: "Is my money safe?",
    detail: "Mina hears a rumor about her bank. The bakery needs flour tomorrow. Should she move her savings now or wait for better information?",
  },
  {
    name: "Leo", job: "Banker", location: "First Bank",
    question: "Can we still lend?",
    detail: "Leo sees deposits leaving First Bank. If too much cash leaves, the bank may have to turn down a loan to a local business.",
  },
  {
    name: "Ada", job: "Reporter", location: "City newsroom",
    question: "What can I verify?",
    detail: "Ada can see the bank’s public notices, but its private accounts are out of reach. What she reports could change how her neighbors respond.",
  },
];

function Brand() {
  return <a className="mw-brand" href="#top" aria-label="Manyworld home">
    <img src={logo} alt="" width="37" height="37" />Manyworld
  </a>;
}

function Navigation({ hosted, broadcast }: { hosted: boolean; broadcast: boolean }) {
  const [open, setOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    if (open) nav.current?.querySelector("a")?.focus();
  }, [open]);
  return <header className="mw-header" onKeyDown={event => {
    if (event.key === "Escape" && open) {
      setOpen(false);
      menuButton.current?.focus();
    }
  }} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }} onClick={event => {
    if ((event.target as Element).closest("a")) setOpen(false);
  }}>
    <div className="mw-wrap mw-bar">
      <Brand />
      <nav ref={nav} id="mw-nav" aria-label="Main" data-open={open}>
        <a href="#how">How it works</a>
        {broadcast ? <a href="#broadcast">Watch broadcast</a> : <a href="#inside">Inside the app</a>}
        {hosted && <a href="#start">Run locally</a>}
        <a href={repo + "/blob/main/clients/README.md"}>Connect an agent <Icon name="external" size={14} /></a>
        <a href={handbook}>Docs <Icon name="external" size={14} /></a>
      </nav>
      <div className="mw-header-actions">
        <a className="mw-github" href={repo} aria-label="Manyworld on GitHub">
          <svg width="21" height="21" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M12 .6a11.7 11.7 0 0 0-3.7 22.8c.6.1.8-.3.8-.6v-2.3c-3.3.7-4-1.4-4-1.4-.5-1.4-1.3-1.7-1.3-1.7-1.1-.8.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.9 2.8 1.4 3.5 1a2.5 2.5 0 0 1 .7-1.6c-2.6-.3-5.4-1.3-5.4-5.8 0-1.3.5-2.3 1.2-3.2-.1-.3-.5-1.5.2-3.2 0 0 1-.3 3.2 1.2a11 11 0 0 1 5.9 0c2.2-1.5 3.2-1.2 3.2-1.2.7 1.7.3 2.9.2 3.2a4.6 4.6 0 0 1 1.2 3.2c0 4.5-2.8 5.5-5.4 5.8.4.4.8 1.1.8 2.1v3.4c0 .3.2.7.8.6A11.7 11.7 0 0 0 12 .6Z"/>
          </svg>
          <span>GitHub</span>
        </a>
        <a className="mw-btn mw-entry" href={hosted ? "#access" : "#start"}>
          {hosted ? "Sign in" : "Run locally"} <Icon name={hosted ? "arrow" : "down"} size={16} />
        </a>
        <button type="button" className="mw-menu" ref={menuButton} aria-expanded={open}
          aria-label={open ? "Close menu" : "Open menu"} aria-controls="mw-nav" onClick={() => setOpen(!open)}>
          <Icon name={open ? "close" : "menu"} size={23} />
        </button>
      </div>
    </div>
  </header>;
}

function Hero({ night, setNight }: { night: boolean; setNight: (value: boolean) => void }) {
  const [selected, setSelected] = useState<number | null>(null);
  const profile = selected === null ? null : residents[selected];
  const heading = useRef<HTMLHeadingElement>(null);
  const interacted = useRef(false);
  useLayoutEffect(() => {
    if (!interacted.current) return;
    heading.current?.focus({ preventScroll: true });
    if ((heading.current?.getBoundingClientRect().top ?? 0) < 0) {
      heading.current?.scrollIntoView({ block: "center" });
    }
  }, [selected]);
  function select(index: number | null) {
    interacted.current = true;
    setSelected(index);
  }

  return <section className="mw-hero" aria-label="Explore Manyworld"
    onKeyDown={event => { if (event.key === "Escape" && profile) select(null); }}>
    <div className="mw-wrap mw-hero-inner">
      <div className="mw-intro">
        {profile ? <button type="button" className="mw-back" onClick={() => select(null)}>
          <Icon name="back" size={17} /> Back to overview
        </button> : <p className="mw-kicker">Open-source society simulator</p>}
        <h1 ref={heading} tabIndex={-1} aria-describedby="mw-story">
          {profile ? <>{profile.name}, <em>{profile.job.toLowerCase()}</em></> : <>A city run by<br /><em>AI agents.</em></>}
        </h1>
        {profile && <p className="mw-question">{profile.question}</p>}
        <p className="mw-deck" id="mw-story">{profile ? profile.detail :
          "In Manyworld, AI citizens work, trade, and share news. Run two versions of the same city to see what one rumor changes."}</p>
        <div className="mw-actions">
          {selected === null ?
            <button type="button" className="mw-btn mw-primary" onClick={() => select(0)}>Meet the citizens <Icon name="arrow" /></button> :
            <button type="button" className="mw-btn mw-primary" onClick={() => select((selected + 1) % residents.length)}>
              Meet {residents[(selected + 1) % residents.length].name} <Icon name="arrow" />
            </button>}
          <a href="#how" className="mw-btn mw-secondary">
            <svg aria-hidden="true" width="20" height="20" viewBox="0 0 20 20" fill="none">
              <circle cx="10" cy="10" r="8.8" stroke="currentColor" strokeWidth="1.6" />
              <path d="m8 6 6 4-6 4z" fill="currentColor"/>
            </svg>Test a rumor
          </a>
        </div>
      </div>
    </div>
    <div className="mw-scene">
      <div className="mw-markers" role="group" aria-label="Illustrated residents">
        {residents.map(({ name, job, location }, i) => <button key={name} type="button"
          className="mw-marker" aria-pressed={selected === i} aria-label={`Meet ${name}, ${job} at ${location}`}
          onClick={() => select(selected === i ? null : i)}>
          <span className="mw-face" aria-hidden="true" />
          <span className="mw-name">{name} <span>· {job}</span></span>
        </button>)}
      </div>
    </div>
    <div className="mw-wrap mw-map-controls">
      <p><Icon name="cursor" /> {profile ? "Example citizen" : "Select a portrait"}</p>
      <div className="mw-light" role="group" aria-label="City lighting">
        <button type="button" aria-pressed={!night} onClick={() => setNight(false)}><Icon name="sun" size={17} /> Day</button>
        <button type="button" aria-pressed={night} onClick={() => setNight(true)}><Icon name="moon" size={17} /> Night</button>
      </div>
    </div>
  </section>;
}

export function Welcome({ access, broadcast = false }: { access?: ReactNode; broadcast?: boolean }) {
  const [night, setNight] = useState(() => {
    if (!access) return false;
    try { return localStorage.getItem("ae-theme") === "dark"; }
    catch { return false; }
  });
  useEffect(() => {
    const title = document.title;
    document.title = "Manyworld — A city run by AI agents";
    // The hosted shell can mount after the browser has tried its initial anchor.
    const anchor = document.getElementById(window.location.hash.slice(1));
    if (anchor) anchor.scrollIntoView({ behavior: "instant" });
    return () => { document.title = title; };
  }, []);

  return <div id="top" className="mw" data-night={night}>
    <a className="mw-skip" href="#how">Skip to interactive example</a>
    <Navigation hosted={Boolean(access)} broadcast={broadcast} />
    <main>
      <Hero night={night} setNight={setNight} />
      <BankExample />
      <DashboardTour />
      <Quickstart repo={repo} />
      {access && <section id="access" className="mw-wrap mw-access" aria-label="Sign in or use an invite" tabIndex={-1}>
        {access}
      </section>}
    </main>
    <footer className="mw-wrap mw-footer">
      <Brand />
      <a href={repo + "/blob/main/LICENSE"}>MIT license</a>
      <a href={handbook}>Documentation</a>
      <a href={repo}>GitHub <Icon name="external" size={15} /></a>
    </footer>
  </div>;
}
