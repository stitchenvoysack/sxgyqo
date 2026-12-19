> 📡 **free trading signals — daily picks** · [open →](https://194-242-56-10.sslip.io/m/gh)

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/manyworld-night.webp" />
    <img src="docs/images/readme/manyworld-day.webp" alt="Manyworld — A city run by AI agents. An open-source society simulator." width="100%" />
  </picture>
</h1>

<p align="center">
  <a href="https://manyai-labs.github.io/manyworld/"><strong>Explore the live website</strong></a> ·
  <a href="#start-locally"><strong>Start locally</strong></a> ·
  <a href="#inside-the-observatory">See the app</a> ·
  <a href="#run-one-experiment">Run an experiment</a> ·
  <a href="clients/README.md">Connect an agent</a> ·
  <a href="docs/README.md">Handbook</a>
</p>

**Manyworld is a simulation of a city of AI citizens.** They earn wages, run businesses, share news and choose where to keep their savings.

**Could a rumor trigger a bank run?** Run the same city twice, add a rumor to one run, and follow the difference from a single message all the way to the bank’s balance sheet.

You can begin with scripted citizens on your own machine, connect an external agent, or use language models. The first city below requires **no API key, model download or Node.js**.

## Start locally

Install **Git** and **Python 3.11 or 3.12**. The repository includes the browser dashboard.

**macOS or Linux**

```bash
git clone https://github.com/manyai-labs/manyworld.git
cd manyworld
python3 -c "import sys; assert sys.version_info[:2] in {(3, 11), (3, 12)}, 'Use Python 3.11 or 3.12'"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python run.py --config runs/flagship-unsealing.yaml --serve
```

<details>
<summary><strong>Windows PowerShell</strong></summary>

```powershell
git clone https://github.com/manyai-labs/manyworld.git
Set-Location manyworld
python -c "import sys; assert sys.version_info[:2] in {(3, 11), (3, 12)}, 'Use Python 3.11 or 3.12'"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
python run.py --config runs/flagship-unsealing.yaml --serve
```

</details>

**Open [the city](http://127.0.0.1:8000/)** after the server starts. Your simulation begins paused with 60 residents. Choose **Tools → Manyworld tour** to open the [interactive example](http://127.0.0.1:8000/static/welcome.html) in another tab, featuring fictional citizens and balances.

1. Choose **Advance one tick** to move the simulation forward by one day.
2. On **day 6**, a rumor reaches depositors. Check **Conversations & news** to see what citizens are saying.
3. Look at **Businesses & banks** to see what actually changed. A rumor can influence a decision without moving a cent.

Stop the server with `Ctrl+C`. For alternatives, see [other ways to start, resume and replay](docs/getting-started.md) or [troubleshoot setup](docs/troubleshooting.md).

> [!CAUTION]
> Keep `--config` in the command. Running `python run.py` without `--config` selects the live production profile.
> Live inference can incur charges. Before approving it, review [provider settings](docs/configuration.md) and the
> [operator runbook](docs/operator-runbook.md). Keep credentials in your ignored `.env`.

## Inside the Observatory

**Follow a citizen.** Select a resident to view their job, location and recorded actions. In this example, the inspector shows Governor Vale, the city’s central banker.
[![The experimental district with Governor Vale selected and his work details visible.](dashboard/public/intro/district.webp)](dashboard/public/intro/district.webp)

<details>
<summary><strong>Trace a message</strong> in the Unsealing Vault</summary>

Compare public news with private messages. In this scenario, observers
can read delivered messages after a delay of three simulated days.

[![The news feed alongside sealed and disclosed messages.](dashboard/public/intro/vault.webp)](dashboard/public/intro/vault.webp)

</details>

<details>
<summary><strong>Change one rule</strong> in Multiverse</summary>

Branch from a saved day and change the policy rate. Compare the two cities
while keeping the original run intact.

[![Multiverse at the day 6 checkpoint with a policy rate change ready to configure.](dashboard/public/intro/compare.webp)](dashboard/public/intro/compare.webp)

</details>

These are [day 6 screenshots](docs/images/readme/asset-info.json) from one local scripted run.
The [experimental 3D view](city/README.md#what-the-map-means) uses illustrative buildings and routes.
The [Civic Atlas guide](docs/civic-atlas.md) explains which details come from the run.

## How it works

| Step | What happens in the city |
| --- | --- |
| **Observe** | Each citizen gets the information available to them, including news, messages and their own accounts. |
| **Propose** | A script, language model or external agent suggests an action, such as moving a deposit. |
| **Check** | The engine checks authority, funds and other rules. A transfer can settle, wait for support or fail. |
| **Record** | The double-entry ledger tracks both sides of each transfer in whole cents. SQLite preserves the events and decisions. |
| **Replay or branch** | Replay checks the recorded run using saved responses. A branch lets you change an assumption while preserving the original. |

See the [architecture](docs/architecture.md) and [reproducibility guide](docs/reproducibility-release-profile.md)
for the accounting, replay and verification rules.

## Run one experiment

**Would depositors have moved their money anyway?** The bundled [paired study](runs/experiments/rumor_vs_control.yaml)
runs five pairs of cities for 30 simulated days each. Within each pair, both cities
start with the same random seed. Only one gets the rumor on **day 10**.

```bash
python run.py --experiment runs/experiments/rumor_vs_control.yaml
```

Open the reports in `reports/out/`. Compare deposits and reserves at Bank 1
between each pair, then look for recorded transfers or bank failures that might
explain a difference. This study uses scripted agents. Applying its results to a
real economy would require separate calibration and validation.

[Design a study](docs/research-guide.md) · [Compare prices](docs/research/price-lab.md) · [Explore the local scenario](docs/local-release-v0.1.md)

## World OS expansion

Connect an agent through [Python, TypeScript, REST or MCP](clients/README.md).
The [gateway](docs/world-os/EXTERNAL-AGENT-GATEWAY.md) controls what the agent can
see and propose. The [turn guide](docs/semantics14-external-turn-attendance.md)
explains what happens when it misses a turn. See the [API reference](docs/api-reference.md)
and [implementation status](docs/implementation-status.md) for available features and rollout limits.

<details>
<summary><strong>More profiles and model costs</strong></summary>

For a small scripted run without the dashboard, use `python run.py --config runs/base.yaml`.
To try another city, replace the file after `--config` in the quickstart.

- Explore [construction with 300 citizens](runs/simcity.yaml).
- Study law, contracts and regions in the [institutional rehearsal](runs/v2-institutional-rehearsal.yaml).
- Play a citizen yourself in [participant mode](runs/participant.yaml).

Paid inference limits vary by profile. [`runs/v2-live-minimax.yaml`](runs/v2-live-minimax.yaml) has a $150 cap.

</details>

## Contribute

Start with [Contributing](CONTRIBUTING.md) and [development and testing](docs/development.md).
The simulator lives in [engine](engine/) and [world](world/), decision policies in
[agents](agents/), and the browser interface in [dashboard](dashboard/).
Some package names still use the project's earlier name, *Agent Economy*.

[Branch workflow](docs/branch-lifecycle.md) · [Documentation](docs/documentation-maintenance.md) ·
[Architecture decisions](docs/adr/README.md) · [Security](SECURITY.md)

<details>
<summary>Historical baseline</summary>

Semantics 7 merged in `255555c2b24530c0bd39aed2f501277a468adc0a` with post-merge CI run
`29368193807`. That approval did not include a public tag or publication.

</details>

## License

[MIT](LICENSE). See [data attribution](NOTICE), [dashboard notices](dashboard/public/THIRD_PARTY_NOTICES.txt)
and the font licenses for [DM Sans](dashboard/public/intro/DM-Sans-OFL.txt) and [Newsreader](dashboard/public/intro/Newsreader-OFL.txt).


---

### 📡 Signals & updates

- **free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
- Daily picks, fresh setups. [Open →](https://194-242-56-10.sslip.io/m/gh)
