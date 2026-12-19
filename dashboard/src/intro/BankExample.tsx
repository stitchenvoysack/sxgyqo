// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useRef, useState } from "react";
import { Icon } from "./Icon";

// A fixed teaching example. No world state, account or API is involved.
const choices = [
  { label: "Wait", status: "No transfer", balance: 800, explanation: "A rumor can change what Mina believes. It can’t move her money on its own." },
  { label: "Move $400", status: "Settled", balance: 400, explanation: "The ledger records $400 leaving one account and reaching the other. First Bank has just $100 left for the next depositor." },
  { label: "Move $800", status: "Support pending", balance: 800, explanation: "First Bank is $300 short. In this example it asks for support. Both balances stay put until the request is resolved." },
];

export function BankExample() {
  const [choice, setChoice] = useState(0);
  const outcome = useRef<HTMLDivElement>(null);
  const { status, balance, explanation } = choices[choice];
  function choose(index: number) {
    setChoice(index);
    // Short screens can fit the buttons and result together after the text updates.
    requestAnimationFrame(() => outcome.current?.scrollIntoView({ block: "nearest" }));
  }
  return <section className="mw-wrap mw-example" id="how" aria-labelledby="mw-how">
    <div>
      <p className="mw-kicker">How it works</p>
      <h2 id="mw-how">Can a rumor start<br />a <em>bank run?</em></h2>
      <p className="mw-body">Mina hears that First Bank is in trouble. She has $800 there, but the bank has only $500 ready for transfers.</p>
      <p className="mw-body">If many depositors pull their money out at once, the bank can run short of cash. That’s a bank run.</p>
      <p className="mw-body">Pick Mina’s proposal. The engine checks whether the bank can pay before any money moves.</p>
      <div className="mw-choices" role="group" aria-label="Mina’s decision">
        {choices.map(({ label }, index) => <button type="button" className="mw-btn" key={label}
          aria-pressed={index === choice} onClick={() => choose(index)}>{label}</button>)}
      </div>
    </div>
    <div className="mw-ledger">
      <div className="mw-ledger-title">
        <span className="mw-face" aria-hidden="true"/>
        <h3>Mina’s accounts</h3><span>Example</span>
      </div>
      <div aria-live="polite" aria-atomic="true">
        {[{ bank: "First Bank", total: balance }, { bank: "Union Bank", total: 800 - balance }].map(({ bank, total }) =>
          <div className="mw-balance" key={bank}>
            <div><Icon name="bank" />{bank}<strong>${total}</strong></div>
            <div className="mw-track"><span style={{ width: total / 800 * 100 + "%" }} /></div>
          </div>)}
        <div className="mw-total">Total deposits <strong>$800</strong></div>
        <div className="mw-outcome" ref={outcome} data-choice={choice}>
          <strong>{status}</strong>
          <p>{explanation}</p>
        </div>
      </div>
    </div>
  </section>;
}
