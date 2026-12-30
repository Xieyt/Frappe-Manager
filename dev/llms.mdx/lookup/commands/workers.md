# fmx workers (/lookup/commands/workers)

Add, change, remove, list and regenerate a bench's custom RQ queues

## Usage [#usage]

```console
$ fmx workers COMMAND [ARGS]...
```

| Command | Description |
|---|---|
| [`fmx workers list`](#fmx-workers-list) | List a bench's custom RQ queues: declared worker count, timeout, and running state |
| [`fmx workers add`](#fmx-workers-add) | Add a custom RQ queue to a bench, and run it here |
| [`fmx workers update`](#fmx-workers-update) | Change an existing custom RQ queue's worker count and/or timeout |
| [`fmx workers remove`](#fmx-workers-remove) | Drain a custom RQ queue's workers, then remove it from the bench's config and containers |
| [`fmx workers apply`](#fmx-workers-apply) | Regenerate a bench's workers compose from its config, and recreate whatever changed |

## `fmx workers list` [#fmx-workers-list]

### Usage [#usage_1]

```console
$ fmx workers list BENCH [OPTIONS]
```

List a bench's custom RQ queues: declared worker count, timeout, and running state

A queue present in common_site_config.json with no running container, or a running container with no config entry, is the mismatch 'fmx workers apply' repairs.

### Examples [#examples]

#### List a bench's custom worker queues [#list-a-benchs-custom-worker-queues]

Each queue's declared worker count, its timeout, and whether its container is running on this machine. The built-in default, short, long and schedule queues always run and are not listed here.

```bash
fmx workers list mybench
```

#### See the same rows as data [#see-the-same-rows-as-data]

```bash
fmx workers list mybench --json
```

### Arguments [#arguments]

<ArgList>
<Arg name="BENCH">
Bench to act on. Omit to pick from the benches you have.
</Arg>
</ArgList>

### Options [#options]

<OptionList>
<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx workers add` [#fmx-workers-add]

### Usage [#usage_2]

```console
$ fmx workers add BENCH QUEUE [OPTIONS]
```

Add a custom RQ queue to a bench, and run it here

Writes the queue to common_site_config.json's workers key, then drains the bench's existing workers and starts the new queue's container, unless --count 0 asked for nothing to run here. Refuses a queue already configured, naming fmx workers update.

### Examples [#examples_1]

#### Add a custom queue with one worker and the default timeout [#add-a-custom-queue-with-one-worker-and-the-default-timeout]

```bash
fmx workers add mybench reports
```

#### Declare a queue without starting it on this machine [#declare-a-queue-without-starting-it-on-this-machine]

The queue is written to common_site_config.json; nothing is started here until fmx workers update raises its count or fmx workers apply regenerates the compose.

```bash
fmx workers add mybench reports --count 0
```

#### See the plan without changing anything [#see-the-plan-without-changing-anything]

```bash
fmx workers add mybench reports --dry-run
```

### Arguments [#arguments_1]

<ArgList>
<Arg name="BENCH" required>
Bench to act on.
</Arg>

<Arg name="QUEUE" required>
Name of the RQ queue to add, e.g. reports.
</Arg>
</ArgList>

### Options [#options_1]

<OptionList>
<Option flag="--count" placeholder="INTEGER" default="1">
Background worker processes this machine runs for the queue. 0 declares the queue without starting anything here.
</Option>

<Option flag="--timeout" placeholder="INTEGER" default="300">
RQ queue timeout in seconds; also the worker's supervisor stop grace.
</Option>

<Option flag="--drain/--no-drain" default="true">
Suspend RQ workers and wait for in-flight jobs before recreating them, and abort if they outlast \[workers].drain_timeout; --no-drain interrupts them instead.
</Option>

<Option flag="--dry-run" default="false">
Print what would change and exit without touching the bench; never prompts.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx workers update` [#fmx-workers-update]

### Usage [#usage_3]

```console
$ fmx workers update BENCH QUEUE [OPTIONS]
```

Change an existing custom RQ queue's worker count and/or timeout

Give --count and/or --timeout; whichever is omitted keeps its current value. Refuses a queue fmx does not know about, naming fmx workers add.

### Examples [#examples_2]

#### Raise a queue's worker count [#raise-a-queues-worker-count]

```bash
fmx workers update mybench reports --count 4
```

#### Change only the timeout, keeping the count [#change-only-the-timeout-keeping-the-count]

```bash
fmx workers update mybench reports --timeout 600
```

### Arguments [#arguments_2]

<ArgList>
<Arg name="BENCH" required>
Bench to act on.
</Arg>

<Arg name="QUEUE" required>
Name of the configured RQ queue to change.
</Arg>
</ArgList>

### Options [#options_2]

<OptionList>
<Option flag="--count" placeholder="INTEGER">
New background worker process count for this machine. Omit to keep the current value.
</Option>

<Option flag="--timeout" placeholder="INTEGER">
New RQ queue timeout in seconds. Omit to keep the current value.
</Option>

<Option flag="--drain/--no-drain" default="true">
Suspend RQ workers and wait for in-flight jobs before recreating them, and abort if they outlast \[workers].drain_timeout; --no-drain interrupts them instead.
</Option>

<Option flag="--dry-run" default="false">
Print what would change and exit without touching the bench; never prompts.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx workers remove` [#fmx-workers-remove]

### Usage [#usage_4]

```console
$ fmx workers remove BENCH QUEUE [OPTIONS]
```

Drain a custom RQ queue's workers, then remove it from the bench's config and containers

Refuses a queue fmx does not know about. The drain runs before anything is written, so a timeout leaves the queue and its config untouched.

### Examples [#examples_3]

#### Drain and remove a custom queue [#drain-and-remove-a-custom-queue]

```bash
fmx workers remove mybench reports
```

#### See the plan without changing anything [#see-the-plan-without-changing-anything_1]

```bash
fmx workers remove mybench reports --dry-run
```

### Arguments [#arguments_3]

<ArgList>
<Arg name="BENCH" required>
Bench to act on.
</Arg>

<Arg name="QUEUE" required>
Name of the configured RQ queue to remove.
</Arg>
</ArgList>

### Options [#options_3]

<OptionList>
<Option flag="--drain/--no-drain" default="true">
Suspend RQ workers and wait for in-flight jobs before recreating them, and abort if they outlast \[workers].drain_timeout; --no-drain interrupts them instead.
</Option>

<Option flag="--dry-run" default="false">
Print what would change and exit without touching the bench; never prompts.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>

## `fmx workers apply` [#fmx-workers-apply]

### Usage [#usage_5]

```console
$ fmx workers apply BENCH [OPTIONS]
```

Regenerate a bench's workers compose from its config, and recreate whatever changed

The repair for a bench whose fmx workers list shows a queue with no running container, or vice versa. Drains the existing workers first, then regenerates docker-compose.workers.yml and recreates only the services that changed.

### Examples [#examples_4]

#### Repair a bench whose config lists a queue with no running container [#repair-a-bench-whose-config-lists-a-queue-with-no-running-container]

fmx workers list shows the mismatch; this regenerates docker-compose.workers.yml from the config and recreates whatever changed, after a drain.

```bash
fmx workers apply mybench
```

#### Regenerate custom queues only, leaving the default short/long workers alone [#regenerate-custom-queues-only-leaving-the-default-shortlong-workers-alone]

```bash
fmx workers apply mybench --no-include-default-workers
```

### Arguments [#arguments_4]

<ArgList>
<Arg name="BENCH" required>
Bench to act on.
</Arg>
</ArgList>

### Options [#options_4]

<OptionList>
<Option flag="--include-default-workers" default="true">
Include the default short/long workers when regenerating.
</Option>

<Option flag="--include-custom-workers" default="true">
Include custom queues when regenerating.
</Option>

<Option flag="--drain/--no-drain" default="true">
Suspend RQ workers and wait for in-flight jobs before recreating them, and abort if they outlast \[workers].drain_timeout; --no-drain interrupts them instead.
</Option>

<Option flag="--dry-run" default="false">
Print what would change and exit without touching the bench; never prompts.
</Option>

<Option flag="--json" default="false">
Emit this command's result as JSON on clean stdout.
</Option>

<Option flag="--fields" placeholder="FIELD...">
Keys to keep in the --json result, comma-separated or repeated, e.g. --fields name,status. Ignored without --json.
</Option>
</OptionList>