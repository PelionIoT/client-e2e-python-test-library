# Building and deploying this repo

This repo builds the images listed in `nucloud.env` from its development
branch: `nucloud` where the repo keeps one beside the upstream `master`, else
`main`. The checkout has one worktree and lives where nucloud's `setup.sh`
placed it, beside the Nucloud checkout or under the roots named in the
workspace's `nucloud.conf`. `archive/<tag>` records the archived production
image digest.
The rules are in [nucloud standards](https://github.com/IzumaNetworks/nucloud/blob/main/docs/standards.md),
the stages in [nucloud setup](https://github.com/IzumaNetworks/nucloud/blob/main/docs/setup.md).

## Set up this machine

```sh
make install             # ./setup.sh: Nucloud's tools, this checkout's stage base, then the repo's own setup
./setup.sh               # the same, from any directory
```

`./setup.sh` finds the Nucloud checkout through `NUCLOUD_DIR`, then
`INFRA_ROOT` in the nearest `nucloud.conf`, then `../nucloud` and
`../../INFRA/nucloud`. Without one it prints the expected path and changes
nothing. It runs Nucloud's shared setup for this repository alone: the tools
(izmm and Exonet), the stage rooms this host belongs to, the `.izlocal` that
points the stage base at that checkout, and the build context. It then runs
`setup.local.sh`, the repository's own setup, when the repository has one, and
exits with its status. When the repository's own Makefile defines `install`,
`make install` runs that rule afterwards. `make setup` is different: it
prepares a test suite's fixtures on a stage.

## Check this machine

```sh
make help                # targets, the variables they read, this repo's own targets
make prereqs             # host tools, the Docker engine, izmm, stages and each cloud's credentials
```

`make prereqs` groups its checks under three headings.

- **Build environment** lists the common tools, their versions and the selected Docker engine when the repo builds images.
- **Repository requirements** checks tools such as Syft for SBOMs, build secrets and repository-specific dependencies.
- **Machine and stage access** checks declared facts and the access this repo needs. Test suites verify their selected API credentials. For image repositories, a stage kubeconfig at `~/.kube/nucloud/<stage>` must name that stage as its current context and allow listing Helm release secrets in its context namespace. Plain `make prereqs` checks every Kubernetes stage, including production stages, using read-only authorization checks. For each stage without a local kubeconfig, it checks the encrypted izmm kubeconfig. Missing credentials, denied permissions and connection errors fail the check. API-only endpoints have no Kubernetes deployment target.

The summary lists failures and exits with status 1 if any check fails. Set `NO_COLOR=1` or `COLOR=never` to disable color. The helper requires Bash 4.3 or newer on `PATH`.

Run `make prereqs MACHINE=k3s-ed` to check one stage. The installed
`izmm` must support `izmm fact check`. Nucloud setup installs the CLI.
The project's checked-in `.iz` pins the shared cloud definition in
`[extends.clouds]`. Store shared public values in that base and declare
suite-specific requirements under the relevant machine's `facts` table.
Use `required_for = "all"` for every prerequisite check or list the
workflows that need the fact. Facts without a selector are optional.
Provide operator secrets through `izmm fact set`.

The checker reads the effective definition with
`izmm definition show --view document --format json`. Test suites select
credential workflows through `CREDENTIALS` and `ACCOUNT`. Add explicit
workflow names to `FACT_SETS` in `nucloud.env` when the suite needs them.
Make passes each selector to `izmm fact check` with `--required-for`
and reports missing or unencrypted facts by name.
Each shared machine declares its public `cloud.api_url`, `cloud.distribution`,
and `kubeconfig_path` in `.iz`. A named account inherits the machine's API
URL unless it has an explicit URL. Credentials still come from the selected
account. Suite setup owns device fixtures. A successful fact check verifies local
availability. The API access check verifies the configured account can sign in.

In a repo that has its own Makefile, `make help` ends with that Makefile's
targets. Any target nucloud does not define runs the repo's own rule. For one
nucloud also defines, such as `build` or `clean`, `NATIVE=1 make <target>` runs
the repo's rule.

## Build

```sh
make images              # images and tags
make build               # build every image inside Docker
make build ONLY=<name>   # one image
```

Builds run entirely in Docker for `linux/amd64` on the workspace's build
context: `DOCKER_CONTEXT` in the nearest `nucloud.conf` above this checkout
(nucloud's `setup.sh` writes it at the workspace root), else in
`~/.config/nucloud/nucloud.conf`.
`DOCKER_CONTEXT=<name>` in your shell overrides it; with neither, Docker's
current context builds. Any Linux engine works, local or remote: an amd64 host
builds natively, and Docker Desktop on an Apple silicon Mac (`desktop-linux`)
builds the same images under emulation, more slowly. `make prereqs` names the
context, where it came from and its engine, and fails when the engine is not
Linux. `make image` also builds the
images. Nucloud build and deploy targets run independently of
the repository's native host build prerequisites. Build
secrets named in `nucloud.env` (`SECRETS`) come from environment variables
and reach the build as BuildKit secrets, never as layers. A repo with
`SSH=1` reads private git dependencies through your ssh agent.

## Deploy to a k3s stage

```sh
make deploy MACHINE=k3s-trav-c
make deploy MACHINE=k3s-cypress
make deploy              # on a terminal: pick the stage from a list
```

Every stage target takes `MACHINE=<stage>`. Without it, a terminal shows a
numbered list of the stages in `.iz` and `.izlocal`; answer with a number or
a stage name. Without a terminal, the target exits naming the stages.
Once the stage is known, the target prints in orange the full command it
amounts to, picked and defaulted values included, such as
`==> make test MACHINE=k3s-trav-c REPORT=http://127.0.0.1:8766`; rerun that
line to skip the list.

`make deploy` builds the images, imports them, upgrades their releases and
ends with the same table `make running` prints. Use
`make deploy-only` to import and apply images that already exist on the
selected Docker context:

```sh
make deploy-only MACHINE=k3s-ed IMAGE_SUFFIX=nucloud.dev.abcdef0
```

`IMAGE_SUFFIX` selects the exact suffix from a completed build, including
any dirty-tree hash. Omit it to select the current checkout's image tags.
Every selected image must exist and match the configured platform before
any import or Helm upgrade starts. Missing images cause an error; this
command never builds, pulls or pushes images. `make deploy` rejects
`IMAGE_SUFFIX` so a build cannot overwrite an earlier build's selected tag.

`deploy` finds the stage's Incus remote and instance in `.iz`, which every repo
carries. `.iz` defines the shared clouds: the K3s clouds `k3s-ed`, `k3s-trav-c`
and `k3s-golden` and the Kubernetes (k8s) cloud `staging`, all on the `D71`
remote, and lists `k3s-golden` and `staging` under `[nucloud] production`:
`deploy`, `deploy-only` and `image-load` refuse a production stage and leave
it out of the list, while `running`, `stage-check` and `kubeconfig` read it.
`.izlocal` beside it holds private machines, such as `k3s-cypress` on the
`cypressLinux` remote, and local overrides; it is never committed, and is
created once from the template and left as you edit it. izmm reads
`~/.config/izmm/global.iz`, then `.iz`, then `.izlocal`; a later file
replaces an earlier one field by field. The helper reads the same files as
structured TOML (`nucloud-cloud.py`): a stage is a top-level
`[machine.<stage>]` entry, and its nested `labels`, `facts` and `functions`
tables are its metadata. A stage that no file defines, a checkout without
`.iz` and a machine without izmm on `PATH` each stop the run before
anything is built or imported.

Each Kubernetes cloud carries `labels = { class = "kubernetes", distribution
= "k3s" }` (or `"k8s"`) and a `kubeconfig_path` fact. The class attaches the
shared `fetchKubeconfig` producer in `global.iz`, which caches the cloud's
kubeconfig as an encrypted izmm fact; a kubeconfig stored with
`izmm fact set <stage> kubeconfig - --secret` is enough without it.
`deploy` points the kubeconfig at the VM's LAN address. The kubeconfig lives in a private temporary file for the run and is
never written into the repo. The chart of each release comes from the
release's newest record in the cluster, and the upgrade keeps the release's
current values and namespace, sets this repo's image tags and waits for its
workloads across their namespaces. A release that renders vendored
subcharts, which Helm does not keep in its record, takes its chart from an
`izuma-dm-platform` checkout: `NUCLOUD_PLATFORM`, default
`../../INFRA/izuma-dm-platform`, where `setup.sh` places it. `paas` and `zookeeper-nucloud` have
such releases. The release each image goes to is the last field of its
`nucloud.env` entry.

```sh
make stage-check MACHINE=k3s-ed   # check that the Kubernetes API answers using the stage kubeconfig
make kubeconfig MACHINE=k3s-ed    # print the stage's kubeconfig; nothing is written
make running MACHINE=k3s-ed       # a table of this repo's releases and the build each workload runs
```

`make running` prints one table per release: each workload, its readiness,
its image and the commit it was built from, with how far that commit is
behind this checkout's branch. On a terminal the branch, the commits and the
images link to GitHub.

## Test repos

A repo whose `nucloud.env` sets `KIND=tests` holds a suite instead of a service:

```sh
make prereqs MACHINE=staging # host tools, Docker, izmm and staging's credentials; changes nothing
make setup MACHINE=staging   # create or verify the suite's own fixtures; safe to repeat
make test MACHINE=staging    # run setup, then the suite against the stage's API
```

Without `MACHINE=`, a terminal offers the stages. Credentials are encrypted
izmm facts on each cloud, never files: `cloud.api_key`, and for suites
that log in `cloud.admin_user`, `cloud.admin_password`, `cloud.root_user` and
`cloud.root_password`; `cloud.api_url` names an API other than
`https://api.<stage>.izuma.io`. Store one with
`izmm fact set <stage> cloud.api_key - --secret`, which reads the value
from standard input. `CREDENTIALS=` in `nucloud.env` names the ones
`make prereqs` requires; the suite receives every one the cloud holds as
`NUCLOUD_API_KEY`, `NUCLOUD_USER` and so on. `ACCOUNT=<name>` runs as another
test account on the stage, from its `cloud.accounts.<name>.*` facts.
`ACCOUNTS=(staging=edge k3s-golden=onprem)` in `nucloud.env` names the
account a suite uses on each stage; `ACCOUNT=` on the command line wins.
An account without both of its own root facts uses the stage's
`cloud.root_user` and `cloud.root_password`, never a mixed pair.
`EXTRA_ACCOUNTS=(k3s-golden=edge)` passes more accounts beside it: each
encrypted `cloud.accounts.<name>.{api_key,admin_user,admin_password,config_json}`
fact the stage holds reaches the suite as
`NUCLOUD_ACCOUNT_<NAME>_{API_KEY,USER,PASSWORD,CONFIG_JSON}` (`<NAME>`
upper-cased, `-` as `_`), masked in the output like the run's own key.
`SUITES=<paths>` narrows the run to those folders or tests, for suites that
read it. The suite container starts detached; a container still Created after
`SUITE_START_TIMEOUT` seconds (default 120, set in `nucloud.env`) aborts the run,
since the Docker engine never started it. A HUP, INT or TERM to make at any
point after the container exists stops it, with 60 s (SIGTERM) for its EXIT trap.
The container carries the label `nucloud.run=$NUCLOUD_RUN_ID`, so the runner
finds and stops it after a run it stopped or timed out. A suite copies its service logs to `$NUCLOUD_LOGS`, from an EXIT
trap; when the container stops, make copies them to `.nucloud-logs/<stage>/`
here, also from a remote Docker context, each text file masked like the
output. Each run empties that folder first, so every report in it is that run's. `.dockerignore` excludes `.nucloud-logs/`, and a build whose context
holds that folder without the exclusion is refused, so no image carries
earlier runs' logs. Python 3 suites write one line per
HTTP request to `.nucloud-logs/<stage>/http.log`
(`<case> <METHOD> <url without query> <status>`, tab-separated; `<case>` is the pytest id or the behave `<feature file>::<scenario>`), through
`nucloud-http.py` installed as the container's `sitecustomize`. A 2xx answer to a
POST made through `requests` whose JSON carries a top-level `id` adds
`<case> <url> <id>` to `.nucloud-logs/<stage>/http-ids.log`, so records a run
leaves behind can be deleted by id; no other part of an answer is kept.
`HTTP_LOG=no` turns both off. pytest prints each case's duration (`--durations=0` in
`PYTEST_ADDOPTS`); `TIMINGS=no` turns that off. `nucloud-redact.py` masks the suite's output and the copied logs: the key, the
passwords, every `ak_` API key, and every private key, PEM or base64-encoded
(one token, or a wrapped block of base64 lines). The runner masks the logs it
keeps with the same file.

### Registered targets

Pass the machine key from `.iz` or `.izlocal` to `make test MACHINE=<machine>`.
For example, a private machine with a custom API port and a device TCP listener
can declare its public configuration in `.izlocal`:

```toml
[machine.example-cloud]
provider = "incus"
remote = "example-remote"

[machine.example-cloud.facts]
lwm2m_tcp_origin = "coaps://device.example.test:5684"
```

The operator sets `cloud.api_url` to the provisioned HTTPS origin, including
any nondefault port. Use the provisioned LwM2M TCP listener for
`lwm2m_tcp_origin` when a suite connects a device. Keep credentials in encrypted
izmm facts. A private administrative listener belongs to the provisioning
tool that uses it.

A suite that verifies its destination sets `TARGET_BINDING=required` in
`nucloud.env`. The host resolves the selected registration and account, then
copies their public target record into the container before it starts. The
container wrapper runs `python3 ./nucloud-target.py verify` before its first
request. A wrapper that writes cloud data uses `verify --write`, which also
checks the registered read-only policy. Host wrappers use `verify-host` with
the same option. Each suite retains its account and resource ownership checks.

Device suites resolve the TLS listener separately from the API. Inspect the
registered bootstrap, LwM2M or native TCP listener with
`python3 nucloud-device-target.py check <machine> --service <bootstrap|lwm2m|lwm2m_tcp>`.
The public device catalog records the listeners from the platform's rendered
bootstrap server ConfigMap. An operator can supply an exact `bootstrap_origin`,
`lwm2m_origin` or `lwm2m_tcp_origin` machine fact in `.izlocal` for a private
listener. An absent or different listener stops the device connection.

The public certificate monitor checks eight TLS roles. A registered
`api.<base>` machine uses the original service names under `<base>`. For a
custom service layout, set the `certificate_endpoints` machine fact in
`.izlocal` to a TOML table. Set `portal`, `admin`, `utils`, `grafana`, and
`gateways` to HTTPS origins and `lwm2m` and `bootstrap` to CoAPS origins.
The API role uses the registered HTTPS origin and port. If the table
includes `api`, its value must match that registration. Inspect the eight
roles with `python3 nucloud-certificate-targets.py check <machine>` in the
monitor checkout. The image runs without account credentials or alert delivery.

The shared checks cover what every repo needs. `nucloud.env` adds this
repo's own needs, and `make prereqs` runs them in the same colored format:

- `HOST_TOOLS=("kubectl|hsm setup" "py:yaml|kubeconfig parsing")` lists host
  tools and python3 modules, each with what needs it.
- `CREDENTIALS=(API_KEY USER PASSWORD)` names the `cloud.*` facts each cloud
  must hold.
- `PREREQS_CMD=(scripts/nucloud-prereqs.sh)` runs in the repository section, read-only, for
  anything else: repo-specific facts such as `bdd.hsm.signing_key`, or a
  tool needed only for one feature. A bash script calls `chk_ok`,
  `chk_fail`, `chk_note` and `chk_tool`; a script in another language prints
  with the `NUCLOUD_CHECK_OK`, `NUCLOUD_CHECK_FAIL`, `NUCLOUD_CHECK_WARN`,
  `NUCLOUD_CHECK_NAME` and `NUCLOUD_CHECK_OFF` colors. Either exits 1 on a
  failure.

`nucloud.env` is bash, so a check can depend on the run, for example
`[[ ${FEATURE:-} != hsm_* ]] || HOST_TOOLS+=("incus|hsm helper image")`.
Every file these checks use lives in this repo, so the repo runs on its own.

`make test` runs the suite's setup first. Setup is the suite's own code: it
creates or verifies the fixtures the suite owns, so a cloud with only its
credentials needs no other preparation. A setup failure prints
`setup: <repo> failed on <stage>` and the cases do not run, so it never reads
as a test result. A suite whose cases create and delete everything they use
has no separate setup; its `nucloud.env` says so in one line,
`# setup: none — <why>`. The deploy targets refuse a test repo. See [standards](https://github.com/IzumaNetworks/nucloud/blob/main/docs/standards.md#test-repos).

## Select and time test cases

Every test case carries tags from `test-tags.toml`: whether it writes to the
cloud and how (`cloud:read-only`, `cloud:apiwrites`, `cloud:login`, and
`cloud:manipulator:pod`, `:kubectl`, `:ssh` or `:db` for each way it reaches
the cloud outside its API), what it needs (`needs:hsm`, `needs:device`,
`needs:offline` for a case that calls no cloud), what it proves (`kind:rejection`) and whether it runs by
default (`lifecycle:deprecated`, `risk:insecure` and the other `exclude`
tags do not). This repo's own tags use its prefix and live in
`test-tags.local.toml`. The rules are in
[testing](https://github.com/IzumaNetworks/nucloud/blob/main/docs/testing/tags.md#rules).

```sh
make tags                                  # every case and its tags
make tags MACHINE=staging                  # the cases a staging run takes
make tags TAGS=lifecycle:deprecated        # the cases that selection runs
make test MACHINE=k3s-golden TAGS=needs:hsm EXCLUDE_TAGS=cloud:apiwrites
make tags-check                            # fail on an unknown, ungrouped or dropped tag
make test-timings                          # each test's measured average and tier
```

`TAGS=` selects cases carrying any of the named tags, and an `exclude` tag
runs only when it is named. `EXCLUDE_TAGS=` always wins. On a read-only
stage only `cloud:read-only` and `needs:offline` cases run. `TEST_FRAMEWORK=` in
`nucloud.env` (`behave`, `cucumber`, `pytest`) turns the selection into the
framework's own arguments, which the suite receives as `NUCLOUD_TAG_ARGS`.
Tags kept outside the original source sit in `test-tags.cases.tsv`; a tag a
case loses needs a `# removed <case> <tag>: <why>` line in
`test-tags.lock`, then `make tags-check UPDATE=1`.

`make test-timings` reads TESTMASTER's measured runs: fast at 10 seconds or
less, standard up to 120 seconds, slow above that, unmeasured with no
completed run. Tiers are never written by hand.

## Report runs to trackHammer

trackHammer keeps every test repo's results. A run reports what the suite already
prints; no test changes to report.

```sh
make test MACHINE=k3s-golden REPORT=http://127.0.0.1:8766   # send the run; prints its trackHammer page
make test MACHINE=k3s-golden REPORT=./reports/               # write it to a file instead
make report-send REPORT=http://127.0.0.1:8766                # send every report kept for later
make report-send FILE=reports/run-….json REPORT=…            # send one file
make inventory-send REPORT=http://127.0.0.1:8766             # send this repo's cases, tags and about text
make report-check MACHINE=k3s-golden                         # build and check a report from the last run
```

Set `[nucloud] report = "http://127.0.0.1:8766"` in the untracked `.izlocal` to report normal `make test` runs without a command-line destination. `Makefile.nucloud` applies this default, and the Nucloud entrypoint applies it to both isolated and native targets; `make help` shows the value in force. An environment or command-line `REPORT` overrides it, and an explicit empty `REPORT=` disables reporting. `make entrypoint-here DIR=<checkout>` in the Nucloud source checkout refreshes this wrapper without replacing the checkout's stamped templates or tag files.

- `REPORT_TOKEN=` is the bearer token a central trackHammer asks for. It is never
  printed or written to a file.
- A report trackHammer cannot be reached for waits in `.nucloud-logs/reports/pending/`
  until `make report-send`. A report outside trackHammer's standard is never sent; it
  waits in `.nucloud-logs/reports/invalid/` beside a file naming each problem.
- Reporting leaves the exit code of `make test` unchanged. A run with neither a configured destination nor a `REPORT` override reports nothing.
- Every run keeps the suite's masked output as `.nucloud-logs/<stage>/suite.log`.
  The cases come from it, and from JUnit or robot files the run writes, through the
  stamped `nucloud-parse.py`. A suite whose output names no case reports one case for
  the whole suite. `REPORT_PARSER=own` in `nucloud.env` uses this repo's own
  `report-parser.py` instead, for output the shared parser cannot read.

## Tags

A local build is tagged `<upstream>-nucloud.dev.<commit>`, plus a hash of
any uncommitted changes, so each changed tree deploys under a new tag and
its pods restart. CI tags `<upstream>-nucloud.<run number>`. `make push`
pushes only CI tags, so a rebuild can never replace an image a cluster
runs.

## CI

`.github/workflows/nucloud.yml` builds source changes on pull requests
into the development branch and pushes to it. Changes confined to `docs/`,
README files, Markdown, `Makefile`, `Makefile.nucloud`,
`makehelp-nucloud.sh`, `nucloud-cloud.py`, `.dockerignore`, `.iz`, `.izlocal`, `.gitignore` and the workflow file skip CI.
`Dockerfile`, `nucloud.env` and code changes trigger it.

Force a rebuild with `gh workflow run nucloud -R <org/repo> --ref <development branch>`.
CI builds, tests, smoke-checks and writes SBOMs on the five-runner pool.
It pushes images to GHCR from the development branch, then removes its images and
build cache. Every runner service also runs its completion cleanup hook.

## Changes from upstream

`docs/fixes.md` lists every change the development branch makes to build
files or source, and why.

### Parameterized pytest cases

A repository can supply `nucloud-cases.json` with schema `nucloud.case-instances/v1`, a `sources` object mapping repository-relative collection input paths to SHA256 hashes, and an `instances` array of complete parameterized pytest node IDs. Generate IDs from actual pytest collection or retained framework output. Include each original test file and the fixture, configuration and dependency inputs that determine its parameter collection. Optional provenance records the source commit, run IDs and log hashes. Keep credentials and secret parameter values out of the catalog.

Each listed instance replaces its static pytest parent and inherits the parent's source and overlay tags. An explicit instance overlay adds its own tags. Unlisted parents retain their static identity. The tagger rejects duplicate or unknown instances, missing original test-file hashes, paths outside the repository and stale source hashes. Refresh the catalog when a collection input changes. The catalog describes collection identity; it supplies no verdicts and does not prove a case ran.
