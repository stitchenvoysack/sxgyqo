import { useRef, useState } from "react";
import { Icon } from "./Icon";

export function Quickstart({ repo }: { repo: string }) {
  const [windows, setWindows] = useState(false);
  const [feedback, setFeedback] = useState("");
  const code = useRef<HTMLElement>(null);
  const commands = [
    "git clone " + repo + ".git",
    windows ? "Set-Location manyworld" : "cd manyworld",
    (windows ? "python" : "python3") + " -m venv .venv",
    windows ? ".\\.venv\\Scripts\\Activate.ps1" : "source .venv/bin/activate",
    "python -m pip install --require-hashes -r requirements.lock",
    "python run.py --config runs/flagship-unsealing.yaml --serve",
  ].join("\n");

  async function copy() {
    try {
      await navigator.clipboard.writeText(commands);
      if (code.current?.textContent === commands) setFeedback("Copied");
    } catch {
      if (code.current?.textContent !== commands) return;
      window.getSelection()?.selectAllChildren(code.current);
      setFeedback("Use your keyboard or device menu to copy the selected commands.");
    }
  }

  return <section className="mw-start" id="start" aria-labelledby="mw-start-title">
    <div className="mw-wrap">
      <div>
        <p className="mw-kicker">Get started</p>
        <h2 id="mw-start-title">Run your own city.</h2>
        <p className="mw-body">Start with Git and Python 3.11 or 3.12. This scenario uses scripted citizens, so you don’t need an API key.</p>
        <p className="mw-body">Open <a href="http://127.0.0.1:8000/">127.0.0.1:8000</a> and advance to day 6. A rumor reaches depositors. Trace their choices, replay the day, or branch from a checkpoint to compare outcomes.</p>
        <a className="mw-link" href={repo + "/blob/main/docs/local-release-v0.1.md"}>Read the scenario guide <Icon name="external" size={16} /></a>
      </div>
      <div className="mw-terminal">
        <div className="mw-tools">
          <div role="group" aria-label="Terminal">
            {["macOS / Linux", "PowerShell"].map((label, index) =>
              <button type="button" key={label} aria-pressed={windows === Boolean(index)}
                onClick={() => { setWindows(Boolean(index)); setFeedback(""); }}>{label}</button>)}
          </div>
          <button type="button" onClick={copy} aria-label="Copy commands">
            <Icon name={feedback === "Copied" ? "check" : "copy"} size={16} />
            {feedback === "Copied" ? "Copied" : "Copy"}
          </button>
        </div>
        <pre tabIndex={0} aria-label="Local setup commands"><code ref={code}>{commands}</code></pre>
        <span className={feedback === "Copied" ? "mw-sr" : "mw-copy-error"} role="status">{feedback}</span>
      </div>
    </div>
  </section>;
}
