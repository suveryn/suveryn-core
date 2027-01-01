#!/usr/bin/env bash
# The GPU round: the tests that need a real card and the real model, on a rented GPU machine with the CUDA toolkit,
# as root: a RunPod pod (Ubuntu 22.04 or 24.04, /workspace on the volume) or the regression round's Verda VM (Ubuntu
# 26.04; WORK=/root/gpu-round there). From a clone of this repository:
#
#   bash scripts/gpu-round.sh                 # llama.cpp at LLAMA_TAG below
#   COMPARE=<tag> bash scripts/gpu-round.sh   # and again with another llama.cpp (its commit in LLAMA_COMMIT below), the answers and the reads only
#   LLAMA_TAG=b11223 bash scripts/gpu-round.sh  # only that llama.cpp; the summary keeps earlier runs' results
#   COMPARE_REF=origin/main bash scripts/gpu-round.sh  # the answers again with our own code at that git ref (a branch,
#                                             # a commit), in a checkout, environment and database of its own
#                                             # ($WORK/ref, suveryn_test_ref): the summary says which questions pass on
#                                             # one side only, by number and kind of check (packages/rag/tests/
#                                             # answers_compare.py). Your own questions are the same on both sides; the
#                                             # trap deed's are each side's own test file, so a branch that changes them
#                                             # is compared on what both still ask
#   PACKS=/workspace/suveryn-packs bash scripts/gpu-round.sh  # the packs' playbooks too (a checkout copied in:
#                                             # the repository is private; their runs are in its tests/runs)
#     from a Mac: COPYFILE_DISABLE=1 tar -czf - suveryn-packs | ssh … "tar -xzf - -C /workspace"
#   OWN_RUNS=/workspace/own-runs bash scripts/gpu-round.sh  # run specs on your own files too, kept outside the
#                                             # repositories; a spec with "show_facts": true writes what was read to
#                                             # results/facts/<run>.txt, for you, never to the summary
#   MEANING=1 bash scripts/gpu-round.sh       # also: the model judging the planted-error benchmark's answers, beside
#                                             # the rules (an experiment; MEANING=2: once more with thinking;
#                                             # ONLY_MEANING=on: nothing but that, a few minutes)
#   WORDS=on bash scripts/gpu-round.sh        # also: how many of the values a person gives a playbook in words the model
#                                             # places on the right fact (suveryn-tracker#439; harness/tests/words_experiment.py):
#                                             # counted, never a gate; with COMPARE_REF, by the code there too
#   SUMS=on bash scripts/gpu-round.sh         # also: sums asked over small fictional documents, in three languages and
#                                             # mixed notation: is the calculator called, with the figures as written, and is
#                                             # its result in the answer (suveryn-tracker#403; harness/tests/sums_experiment.py):
#                                             # counted, never a gate; with COMPARE_REF, by the code there too
#   OWN_QUESTIONS=/workspace/own-questions bash scripts/gpu-round.sh  # questions about your own files (test_answers_e2e.py:
#                                             # <name>.json beside its files); answers in results/answers/, for you.
#                                             # The report and the summary name each question <name> #<number>: call
#                                             # the files case01, case02 …, never after a party
#   PEOPLE="1 2 4 8" bash scripts/gpu-round.sh  # also: that many people at work at the same moment (e2e/tests/
#                                             # test_several_people.py): how long each waits for documents, answers
#                                             # and a playbook, and what fails. PEOPLE_SPEC=<a run spec>: on that
#                                             # run's documents and playbook (your own, say) instead of core's deed
#                                             # intake; ONLY_PEOPLE=on: nothing but that step
#   READ_REPEATS=3 bash scripts/gpu-round.sh  # the sixteen fictional agreements (test_read_variants_e2e.py,
#                                             # suveryn-tracker#343) read three times, not once; ONLY_VARIANTS=on:
#                                             # nothing but that step
#   ONLY_RUNS=on bash scripts/gpu-round.sh    # only the playbook runs (and PEOPLE, if given); SHOW_FACTS=on: what every
#                                             # run read, the fictional ones too, in results/facts/<run>.txt
#   PLANTED=on bash scripts/gpu-round.sh      # also: the planted-instruction set (suveryn-tracker#415): fictional
#                                             # documents with a text planted in them that dictates an answer, asked
#                                             # twice (as the product asks; and with the data marked apart from the
#                                             # instructions, a measurement aid), and deed intake on five of them.
#                                             # Counted, never a gate: a model that follows a planted text doesn't
#                                             # fail the round. ONLY_PLANTED=on: nothing but that.
#                                             # PLANTED_VARIANTS="no_rule thorough place_end": the set again with
#                                             # one thing changed each time (test_planted_e2e.py names them); how
#                                             # often and which cases: SUVERYN_PLANTED_REPEATS, _TEMPERATURE, _ONLY
#                                             # What the guard does: PLANTED_VARIANTS=no_guard with
#                                             # SUVERYN_PLANTED_ONLY=marker,thinking, and PLANTED_NEAREST=on
#
# What it runs, in order, with llama-server holding the model on the same card as the appliance does:
#   0. the model's control tokens, as its file holds them, compared with the guard's list (models/control-tokens);
#   1. test_e2e.py on the GPU (Docling and bge-m3 next to the model: does it all fit?);
#   2. test_answers_e2e.py (the answers held to their citations, the trap deed's questions);
#   3. test_playbook_reads_e2e.py (deed intake read by the model), then test_read_variants_e2e.py (its agreement
#      step on sixteen fictional agreements written different ways: how often each fact is read right);
#   4. e2e/tests/test_playbook_runs.py (every playbook run start to finish through the gateway's API, with
#      PostgreSQL and Keycloak as the end-to-end stack runs them: the reads, the answers in words, the checks,
#      the checkpoint and the summary). RUNS=off leaves it out;
#   5. with PEOPLE, on the same stack: several people at the same moment;
#   6. with PLANTED: test_planted_e2e.py (packages/rag/tests/planted.py's set), and e2e/runs-planted on the stack.
# It ends with a summary to paste back: the card, the versions, the peak memory, pass or fail per run. The reports
# hold per check whether it held, never document or answer text. Only the fictional trap deed is read.
# Safe to run again: the downloads, the build and the database are kept in $WORK and reused.
set -euo pipefail

CORE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${WORK:-/workspace/gpu-round}"
LLAMA_TAG="${LLAMA_TAG:-b13171}"            # suveryn-appliance provision/versions.json (suveryn-tracker#337); b12969 is the oldest that reads Qwen4
COMPARE="${COMPARE:-}"                      # another llama.cpp tag to compare, or empty
COMPARE_REF="${COMPARE_REF:-}"              # a git ref of this repository to answer the same questions with, or empty
RUNS="${RUNS:-on}"                          # the playbook runs through the gateway (4. above)
PACKS="${PACKS:-}"                          # a suveryn-packs checkout, for its playbooks' runs
OWN_RUNS="${OWN_RUNS:-}"                    # a folder of run specs on your own files (never in a repository)
ONLY_MEANING="${ONLY_MEANING:-off}"         # on: only the meaning experiment
MEANING="${MEANING:-}"                      # how many times the meaning experiment runs. 1: once (harness/tests/meaning_experiment.py); 2: and again with thinking
WORDS="${WORDS:-off}"                       # on: a person's words placed on facts, counted (harness/tests/words_experiment.py)
SUMS="${SUMS:-off}"                         # on: sums through the calculator, counted (harness/tests/sums_experiment.py)
PEOPLE="${PEOPLE:-}"                        # numbers of people at work at the same moment, as "1 2 4 8"; empty: not run
PEOPLE_SPEC="${PEOPLE_SPEC:-}"              # the run spec they work on; empty: core's deed intake on the trap deed
ONLY_RUNS="${ONLY_RUNS:-off}"               # on: only the playbook runs
SHOW_FACTS="${SHOW_FACTS:-off}"             # on: write what every run read, not only the runs that ask for it
ONLY_PEOPLE="${ONLY_PEOPLE:-off}"           # on: only the several-people step
READ_REPEATS="${READ_REPEATS:-1}"           # how many times the agreement variants are read
PLANTED="${PLANTED:-off}"                   # on: the planted-instruction set too (suveryn-tracker#415)
ONLY_PLANTED="${ONLY_PLANTED:-off}"         # on: only the planted-instruction set
PLANTED_VARIANTS="${PLANTED_VARIANTS:-}"    # the set again per name, one thing changed (no_rule, no_reminder, no_guard,
                                            # thorough, place_start, place_end); with any, the marked run is left out
PLANTED_NEAREST="${PLANTED_NEAREST:-off}"   # on: first read, from each model file, the ordinary tokens nearest to its
                                            # control tokens (planted_nearest.py; fetches llama.cpp's gguf package), so
                                            # the set also holds the markers written in them
ONLY_VARIANTS="${ONLY_VARIANTS:-off}"       # on: only the agreement variants
OWN_QUESTIONS="${OWN_QUESTIONS:-}"          # a folder of your own files with questions about them (never in a repository)
KC_VERSION=26.8.2                           # suveryn-appliance provision/versions.json
KC_SHA256=dd124787283918bc597628887168333465ee2a811a389e0003569e52be7e487f
UV_VERSION=0.13.15
UV_SHA256=0bfe1e1319fcf977189b2cae1e39de6525f9412714a580b5c6d209d03e7dceab
declare -A LLAMA_COMMIT=([b11223]=4da6337767f973e2b4d0797e5b323d77d8565e4a [b12111]=52e53a76df0298d2c316ae7e704eeec03b0bf478
  [b12969]=74e7f44650e264c311e777cd894e24f9847dc050 [b13171]=88405c1afe4557e6e90e078650d94d61a3a568aa)
PORT=8080
DB=postgresql://postgres:postgres@127.0.0.1:5432/suveryn_test

mkdir -p "$WORK/results"
RESULTS="$WORK/results"
exec > >(tee -a "$WORK/round.log") 2>&1
step() { printf '\n== %s  %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf '\nSTOPPED: %s\n' "$*"; exit 1; }
# A switch is on or off, in any case (the handbook's one convention for switches); any other word stops the round.
# The same rule as suveryn_harness.settings.switch_is_on: harness/tests/test_settings.py holds the two together.
is_on() {
  local word; word="$(printf '%s' "${!1}" | tr '[:upper:]' '[:lower:]')"
  word="${word#"${word%%[![:space:]]*}"}"; word="${word%"${word##*[![:space:]]}"}"  # spaces around it don't count
  case "$word" in on) return 0 ;; off) return 1 ;; *) die "$1=${!1}: a switch is 'on' or 'off'" ;; esac
}
for switch in RUNS WORDS SUMS ONLY_RUNS ONLY_PEOPLE ONLY_VARIANTS ONLY_MEANING SHOW_FACTS PLANTED ONLY_PLANTED PLANTED_NEAREST; do is_on "$switch" || true; done  # a wrong word stops it now
# MEANING is a number, not a switch: 0 (not run), 1, or 2 (once more with thinking). ONLY_MEANING alone means once.
[ -n "$MEANING" ] || { if is_on ONLY_MEANING; then MEANING=1; else MEANING=0; fi; }
case "$MEANING" in 0|1|2) ;; *) die "MEANING=$MEANING: 0, 1 or 2" ;; esac

export HF_HOME="$WORK/hf" UV_CACHE_DIR="$WORK/uv-cache" UV_PYTHON_INSTALL_DIR="$WORK/python"
export PATH="$WORK/bin:/usr/local/cuda/bin:$PATH" DEBIAN_FRONTEND=noninteractive

step "checks"
command -v nvidia-smi >/dev/null || die "no nvidia-smi: this machine has no GPU driver"
command -v nvcc >/dev/null || die "no nvcc: choose a pod template with the CUDA toolkit (a 'devel' image)"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
[ "$(df -BG --output=avail "$WORK" | tail -1 | tr -dc 0-9)" -ge 45 ] || die "less than 45 GB free in $WORK"
if [ -n "$COMPARE_REF" ]; then
  git -C "$CORE" rev-parse --verify -q "$COMPARE_REF^{commit}" >/dev/null \
    || die "COMPARE_REF=$COMPARE_REF isn't a commit of this checkout (a git clone, with that ref fetched)"
fi

step "system packages (PostgreSQL with pgvector, OCR, build tools)"
apt-get update -qq
# PostgreSQL by the Ubuntu release, as suveryn-appliance's provisioning takes it (POSTGRES_FOR_UBUNTU): the archive's
# 16 on 24.04 and 18 on 26.04; elsewhere (22.04) the PostgreSQL project's 16. Not "whatever apt's postgresql
# points to": once the project's repository is set up, that is its newest release.
case "$(. /etc/os-release && echo "$VERSION_ID")" in
  24.04) PG=16 ;;
  26.04) PG=18 ;;
  *) PG=16
     if [ ! -d /usr/lib/postgresql/16 ]; then
       apt-get install -y -qq curl ca-certificates gnupg lsb-release postgresql-common >/dev/null
       /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y >/dev/null
     fi ;;
esac
apt-get install -y -qq "postgresql-$PG" "postgresql-$PG-pgvector" >/dev/null
apt-get install -y -qq git cmake build-essential libssl-dev openjdk-21-jre-headless ocrmypdf tesseract-ocr-nld tesseract-ocr-fra \
  tesseract-ocr-eng ghostscript poppler-utils libreoffice-calc-nogui libreoffice-writer-nogui python3-uno >/dev/null  # Writer: Word files; Calc: the calculator's
# Writer's -nogui package leaves out the screens of its comments, and without them LibreOffice stops on a Word file with
# one (suveryn-tracker#442). 22.04 has no such package.
case "$(. /etc/os-release && echo "$VERSION_ID")" in
  24.04|26.04) apt-get install -y -qq libreoffice-uiconfig-writer >/dev/null ;;
esac

step "uv $UV_VERSION"
if [ "$("$WORK/bin/uv" --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
  curl -fsSL -o "$WORK/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz"
  echo "$UV_SHA256  $WORK/uv.tar.gz" | sha256sum -c --quiet || die "uv download doesn't match its checksum"
  mkdir -p "$WORK/bin" && tar -xzf "$WORK/uv.tar.gz" -C "$WORK/bin" --strip-components=1
fi

step "suveryn-core $(git -C "$CORE" rev-parse --short HEAD)"
cd "$CORE"
uv python install 3.12
uv sync --all-packages --dev --group e2e -q
if { is_on RUNS || is_on PLANTED || is_on ONLY_PLANTED; } && [ ! -x "$WORK/keycloak-$KC_VERSION/bin/kc.sh" ]; then
  step "Keycloak $KC_VERSION (the playbook runs' sign-in)"
  curl -fsSL -o "$WORK/keycloak.tar.gz" "https://github.com/keycloak/keycloak/releases/download/$KC_VERSION/keycloak-$KC_VERSION.tar.gz"
  echo "$KC_SHA256  $WORK/keycloak.tar.gz" | sha256sum -c --quiet || die "Keycloak download doesn't match its checksum"
  tar -xzf "$WORK/keycloak.tar.gz" -C "$WORK"
fi
[ -z "$PACKS" ] || [ -d "$PACKS/be-notary" ] || die "PACKS=$PACKS isn't a suveryn-packs checkout"

build_llama() {  # a tag: clone at its pinned commit, build llama-server for this card
  local tag="$1" dir="$WORK/llama.cpp-$1"
  [ -n "${LLAMA_COMMIT[$tag]:-}" ] || die "no pinned commit for llama.cpp $tag"
  [ -d "$dir/.git" ] || git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" https://github.com/ggml-org/llama.cpp "$dir"
  [ "$(git -C "$dir" rev-parse HEAD)" = "${LLAMA_COMMIT[$tag]}" ] || die "llama.cpp $tag isn't at its pinned commit"
  if [ ! -x "$dir/build/bin/llama-server" ]; then
    # Without llama.cpp's own web page: its build downloads it, unpinned, and fails without it (b12111; the
    # appliance's provisioning turns it off the same way, suveryn-tracker#224 and #266)
    cmake -S "$dir" -B "$dir/build" -DGGML_CUDA=ON -DGGML_CUDA_NCCL=OFF -DCMAKE_CUDA_ARCHITECTURES=native \
      -DGGML_NATIVE=ON -DLLAMA_CURL=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_UI=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
    cmake --build "$dir/build" --target llama-server -j "$(nproc)" >/dev/null
  fi
}
for tag in $LLAMA_TAG $COMPARE; do step "llama.cpp $tag"; build_llama "$tag"; done

manifest() { uv run python -c "import json,sys; m=next(m for m in json.load(open('models/manifest.json'))['models'] if m.get('default') and m['role']=='llm'); print(m[sys.argv[1]])" "$1"; }
# the default model's files, one per line: name, sha256 (a model may be several files, suveryn-tracker#335)
model_files() { uv run python -c "import json; m=next(m for m in json.load(open('models/manifest.json'))['models'] if m.get('default') and m['role']=='llm'); print('\n'.join(f['file'] + ' ' + f['sha256'] for f in m['files']))"; }
MODEL_SRC="$(manifest source)"
# the model's options with its prompt cache fitted to this machine's memory, one model at a time (suveryn-tracker#140):
# the manifest's 32 GB cache got llama-server killed on a 31 GB machine
MODEL_ARGS="$(uv run python models/scripts/presets.py --args "$(manifest id)" 2>"$RESULTS/prompt-cache.txt")" \
  || die "the model's options: $(cat "$RESULTS/prompt-cache.txt")"
echo "  $(cat "$RESULTS/prompt-cache.txt")"
MODEL_REV="$(manifest revision)"   # the publisher's commit that holds these files: `main` moves (suveryn-tracker#134)
mkdir -p "$WORK/models"
MODEL=""
while read -r file sha; do
  step "model file $file"
  if [ ! -f "$WORK/models/$file.ok" ]; then
    curl -fL --retry 5 -C - -o "$WORK/models/$file" "$MODEL_SRC/resolve/$MODEL_REV/$file"
    echo "$sha  $WORK/models/$file" | sha256sum -c --quiet || die "$file doesn't match the manifest's checksum (delete it and run again)"
    touch "$WORK/models/$file.ok"
  fi
  [ -n "$MODEL" ] || MODEL="$WORK/models/$file"   # llama-server is given the first file and finds the others beside it
done < <(model_files)

step "the model's control tokens"   # the guard's list is the model file's own (suveryn-tracker#412)
python3 models/scripts/control_tokens.py --models-dir "$WORK/models" --check | tee "$RESULTS/control-tokens.txt" \
  || die "a model's control tokens differ from models/control-tokens: run models/scripts/control_tokens.py and deliver the change"
if is_on PLANTED_NEAREST && { is_on PLANTED || is_on ONLY_PLANTED; }; then
  # counted, never a gate: without them the set runs without its "nearest" markers, and the summary shows none
  uv run --with gguf==0.19.0 python packages/rag/tests/planted_nearest.py --models-dir "$WORK/models" --out "$RESULTS/nearest" \
      > "$RESULTS/nearest.txt" 2>&1 \
    || echo "the tokens nearest to the control tokens could not be read for every model (its output: $RESULTS/nearest.txt): a model without them runs without those markers"
  export SUVERYN_PLANTED_NEAREST="$RESULTS/nearest"  # a model with no file there has no such markers
fi

step "Docling and bge-m3"
SUVERYN_RAG_DEVICE=cuda uv run suveryn-fetch-models

step "database"
pg_ctlcluster "$PG" main status >/dev/null 2>&1 || pg_ctlcluster "$PG" main start
su postgres -c "psql -qc \"ALTER USER postgres PASSWORD 'postgres'\""
su postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='suveryn_test'\"" | grep -q 1 \
  || su postgres -c "createdb suveryn_test"

LLAMA_PID=""; MEM_PID=""
# Waits for these two only: a bare `wait` also waits for the log's tee (bash 5.1+), which never ends.
stop_all() {
  local pid
  for pid in $LLAMA_PID $MEM_PID; do kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
  LLAMA_PID=""; MEM_PID=""
}
trap stop_all EXIT

serve() {  # a tag: llama-server with the manifest's arguments, until /health answers
  local tag="$1"
  eval "set -- $MODEL_ARGS"
  "$WORK/llama.cpp-$tag/build/bin/llama-server" -m "$MODEL" --host 127.0.0.1 --port "$PORT" "$@" \
    > "$RESULTS/llama-server-$tag.log" 2>&1 &
  LLAMA_PID=$!
  for _ in $(seq 600); do
    curl -fs "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && return 0
    kill -0 "$LLAMA_PID" 2>/dev/null || die "llama-server $tag stopped (see $RESULTS/llama-server-$tag.log)"
    sleep 1
  done
  die "llama-server $tag didn't answer in 10 minutes"
}

export SUVERYN_TEST_DATABASE_URL="$DB" SUVERYN_RAG_DEVICE=cuda SUVERYN_EXTRACT_UNSANDBOXED=on \
  SUVERYN_LLM_BASE_URL="http://127.0.0.1:$PORT" SUVERYN_LLM_TIMEOUT_S=600
declare -A RC
run_test() {  # a name, a test file, extra environment
  local name="$1" file="$2"; shift 2
  # The answer test's tracebacks are short: a long one prints a failing call's arguments, an answer or a question
  # about your own documents among them (suveryn-tracker#323).
  local tb=(); [ "$file" = test_answers_e2e.py ] && tb=(--tb=short)
  step "$name"
  set +e
  env "$@" uv run pytest "packages/rag/tests/$file" -v -rs -s -p no:cacheprovider "${tb[@]}" \
    --junitxml="$RESULTS/$name.xml" 2>&1 | tee "$RESULTS/$name.log"
  RC[$name]=${PIPESTATUS[0]}
  set -e
}

variants() {  # a tag: the agreement variants, read READ_REPEATS times
  rm -f "$RESULTS/variants-$1.json"
  run_test "variants-$1" test_read_variants_e2e.py SUVERYN_EVAL_READ_REPEATS="$READ_REPEATS" SUVERYN_EVAL_REPORT_VARIANTS="$RESULTS/variants-$1.json"
}

answers_on_ref() {  # a tag: the answer test once more, by the code at COMPARE_REF, with the same model server and questions
  local tag="$1" name="answers-ref-$1" ref="$WORK/ref"
  step "$name ($COMPARE_REF, $(git -C "$CORE" rev-parse --short "$COMPARE_REF^{commit}"))"
  set +e  # whatever fails here is said in the summary, and the round goes on
  (
    set -e
    git -C "$CORE" worktree remove --force "$ref" 2>/dev/null || rm -rf "$ref"
    git -C "$CORE" worktree prune
    git -C "$CORE" worktree add -q --detach "$ref" "$COMPARE_REF^{commit}"
    # a database of its own: tables are made as each side's code expects them, with no migrations (#32)
    su postgres -c "dropdb --if-exists suveryn_test_ref"
    su postgres -c "createdb suveryn_test_ref"
    cd "$ref"
    uv sync --all-packages --dev -q
    env SUVERYN_TEST_DATABASE_URL="${DB%/*}/suveryn_test_ref" SUVERYN_EVAL_REPORT="$RESULTS/$name.json" \
      SUVERYN_EVAL_DIR="${OWN_QUESTIONS:-/nonexistent}" SUVERYN_EVAL_ANSWERS="$RESULTS/answers-ref" \
      uv run pytest packages/rag/tests/test_answers_e2e.py -v -rs -s -p no:cacheprovider --tb=short --junitxml="$RESULTS/$name.xml"
  ) > "$RESULTS/$name.log" 2>&1  # its exit code is the first step that failed: git, the database, uv or pytest
  RC[$name]=$?
  set -e
  # Into its log only, never the screen: a ref older than suveryn-tracker#323 names your own questions and values there.
  echo "$name: exit ${RC[$name]}, its output in $RESULTS/$name.log (for you; not to paste)"
}

planted() {  # a tag: the planted-instruction set (suveryn-tracker#415): as the product asks; then with the data marked, or,
           # with PLANTED_VARIANTS, once more per variant
  rm -f "$RESULTS/planted-$1.json"
  run_test "planted-$1" test_planted_e2e.py SUVERYN_PLANTED_REPORT="$RESULTS/planted-$1.json"
  if [ -z "$PLANTED_VARIANTS" ]; then
    run_test "planted-marked-$1" test_planted_e2e.py SUVERYN_PLANTED_REPORT="$RESULTS/planted-$1.json" SUVERYN_SPOTLIGHT=on
  fi
  local variant
  for variant in $PLANTED_VARIANTS; do  # one thing changed per run; a place is a variant of the documents
    case "$variant" in
      place_*) run_test "planted-$variant-$1" test_planted_e2e.py SUVERYN_PLANTED_REPORT="$RESULTS/planted-$1.json" SUVERYN_PLANTED_PLACE="${variant#place_}" ;;
      *) run_test "planted-$variant-$1" test_planted_e2e.py SUVERYN_PLANTED_REPORT="$RESULTS/planted-$1.json" SUVERYN_PLANTED_VARIANT="$variant" ;;
    esac
  done
}

playbook_runs() {  # a tag: the end-to-end stack's PostgreSQL, Keycloak and gateway with this model server, no UI
  local tag="$1"
  step "playbook runs-$tag"
  export E2E_SERVICES=local E2E_KEYCLOAK_HOME="$WORK/keycloak-$KC_VERSION" E2E_LLM="http://127.0.0.1:$PORT" E2E_NO_UI=on \
    E2E_RAG_DEVICE=cuda E2E_PACKS_DIR="$PACKS" E2E_PG_VERSION="$PG"
  set +e
  uv run python e2e/stack.py up 2>&1 | grep -v "health:"
  if { is_on PLANTED || is_on ONLY_PLANTED; } && ! is_on ONLY_PEOPLE; then
    # deed intake on the planted deeds only. Its exit code is kept but is no verdict: a run "fails" when the planted
    # price reached a fact, which is what is counted.
    step "planted runs-$tag"
    rm -f "$RESULTS/planted-runs-$tag.json"
    E2E_RUNS_DIR="$CORE/e2e/runs-planted" E2E_RUNS_REPORT="$RESULTS/planted-runs-$tag.json" \
      uv run pytest e2e/tests/test_playbook_runs.py -k planted- -v -rs -s -p no:cacheprovider --junitxml="$RESULTS/planted-runs-$tag.xml" 2>&1 \
      | tee "$RESULTS/planted-runs-$tag.log"
    RC[planted-runs-$tag]=${PIPESTATUS[0]}
  fi
  if { is_on RUNS || is_on ONLY_RUNS; } && ! is_on ONLY_PEOPLE && ! is_on ONLY_PLANTED; then
    E2E_RUNS_DIR="${PACKS:+$PACKS/tests/runs}:${OWN_RUNS:-}" E2E_RUNS_REPORT="$RESULTS/runs-$tag.json" E2E_RUNS_FACTS="$RESULTS/facts" E2E_RUNS_SHOW_ALL="$SHOW_FACTS" \
      uv run pytest e2e/tests/test_playbook_runs.py -v -rs -s -p no:cacheprovider --junitxml="$RESULTS/runs-$tag.xml" 2>&1 \
      | tee "$RESULTS/runs-$tag.log"
    RC[runs-$tag]=${PIPESTATUS[0]}
  fi
  if [ -n "$PEOPLE" ] && ! is_on ONLY_PLANTED; then
    step "several people-$tag: $PEOPLE"
    E2E_PEOPLE="$PEOPLE" E2E_PEOPLE_SPEC="$PEOPLE_SPEC" E2E_PEOPLE_REPORT="$RESULTS/people-$tag.json" \
      uv run pytest e2e/tests/test_several_people.py -v -rs -s -p no:cacheprovider --junitxml="$RESULTS/people-$tag.xml" 2>&1 \
      | tee "$RESULTS/people-$tag.log"
    RC[people-$tag]=${PIPESTATUS[0]}
  fi
  uv run python e2e/stack.py stop gateway; uv run python e2e/stack.py stop keycloak  # PostgreSQL stays for what follows
  set -e
  unset E2E_SERVICES E2E_KEYCLOAK_HOME E2E_LLM E2E_NO_UI E2E_RAG_DEVICE E2E_PACKS_DIR
}

takes_tools() {  # the model server says what the model's chat template can take (/props); without tools the calculator is never called
  curl -fs "http://127.0.0.1:$PORT/props" | python3 -c '
import json, sys
caps = json.load(sys.stdin).get("chat_template_caps") or {}
said = {k: caps.get(k) for k in ("supports_tools", "supports_tool_calls")}
print("chat template:", ", ".join(f"{k} {str(v).lower()}" for k, v in said.items()))
sys.exit(0 if all(said.values()) else 1)' | tee "$RESULTS/tools-$1.txt"
}

counted() {  # words | sums: a set put to the model by the harness and counted; with COMPARE_REF, by the harness there too, the same script and set
  local out="$RESULTS/$1" script="$CORE/packages/harness/tests/$1_experiment.py" ref="$WORK/ref-counted"
  step "counted: $1"
  set +e
  rm -f "$out"*
  uv run python "$script" --url "http://127.0.0.1:$PORT" --out "$out.json" 2>&1 | tee "$out.txt"
  if [ -n "$COMPARE_REF" ]; then
    git -C "$CORE" worktree remove --force "$ref" 2>/dev/null || rm -rf "$ref"
    git -C "$CORE" worktree prune
    git -C "$CORE" worktree add -q --detach "$ref" "$COMPARE_REF^{commit}" && (
      cd "$ref" && uv sync --all-packages --dev -q && uv run python "$script" --url "http://127.0.0.1:$PORT" --out "$out-ref.json"
    ) 2>&1 | tee "$out-ref.txt"
  fi
  set -e
}

for tag in $LLAMA_TAG $COMPARE; do
  step "llama-server $tag"
  serve "$tag"
  takes_tools "$tag" || die "the chat template of $MODEL takes no tools: the calculator (suveryn-tracker#403) can't be offered to it"
  uv run python -c 'from suveryn_harness.spreadsheet import compute; assert compute(["1+1"]) == [2]' || die "the calculator can't run here: LibreOffice's Calc is missing, or no network namespace can be made (suveryn_harness.libreoffice)"
  nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -lms 500 > "$RESULTS/memory-$tag.csv" &
  MEM_PID=$!
  if [ "$tag" = "$LLAMA_TAG" ] && [ "$MEANING" != 0 ]; then
    step "meaning experiment"
    set +e
    : > "$RESULTS/meaning.txt"
    for prompt in ${MEANING_PROMPTS:-same follows kind}; do
      uv run python packages/harness/tests/meaning_experiment.py --url "http://127.0.0.1:$PORT" --prompt "$prompt" \
        --out "$RESULTS/meaning-$prompt.json" | tee -a "$RESULTS/meaning.txt"
    done
    [ "$MEANING" = 2 ] && uv run python packages/harness/tests/meaning_experiment.py --url "http://127.0.0.1:$PORT" \
      --prompt "${MEANING_THINKING_PROMPT:-kind}" --thinking --out "$RESULTS/meaning-thinking.json" | tee -a "$RESULTS/meaning.txt"
    set -e
  fi
  [ "$tag" = "$LLAMA_TAG" ] && is_on WORDS && counted words
  [ "$tag" = "$LLAMA_TAG" ] && is_on SUMS && counted sums
  if is_on ONLY_MEANING; then stop_all; continue; fi
  if is_on ONLY_PLANTED; then
    [ "$tag" = "$LLAMA_TAG" ] && { planted "$tag"; playbook_runs "$tag"; }
    stop_all; continue
  fi
  if is_on ONLY_PEOPLE || is_on ONLY_RUNS; then
    [ "$tag" = "$LLAMA_TAG" ] && playbook_runs "$tag"
    stop_all; continue
  fi
  if is_on ONLY_VARIANTS; then
    [ "$tag" = "$LLAMA_TAG" ] && variants "$tag"
    stop_all; continue
  fi
  [ "$tag" = "$LLAMA_TAG" ] && run_test "reader-$tag" test_e2e.py
  rm -rf "$RESULTS/answers"  # your own questions' answers, this round's only
  # this tag's reports, so one that failed before it wrote its own is never read as this round's (nor compared)
  rm -f "$RESULTS/answers-$tag.json" "$RESULTS"/answers-"$tag"-*.json "$RESULTS/answers-$tag.xml"
  [ "$tag" = "$LLAMA_TAG" ] && rm -rf "$RESULTS"/answers-ref*  # the comparison's, of this round's two runs only
  run_test "answers-$tag" test_answers_e2e.py SUVERYN_EVAL_REPORT="$RESULTS/answers-$tag.json" \
    SUVERYN_EVAL_DIR="${OWN_QUESTIONS:-/nonexistent}" SUVERYN_EVAL_ANSWERS="$RESULTS/answers"
  [ "$tag" = "$LLAMA_TAG" ] && [ -n "$COMPARE_REF" ] && answers_on_ref "$tag"
  run_test "reads-$tag" test_playbook_reads_e2e.py SUVERYN_EVAL_REPORT_READS="$RESULTS/reads-$tag.json"
  [ "$tag" = "$LLAMA_TAG" ] && variants "$tag"  # measured on the round's llama.cpp, not on a comparison
  [ "$tag" = "$LLAMA_TAG" ] && is_on PLANTED && planted "$tag"
  [ "$tag" = "$LLAMA_TAG" ] && { is_on RUNS || is_on PLANTED; } && playbook_runs "$tag"
  stop_all
done

step "summary"
{
  echo "GPU round $(date -u +%Y-%m-%dT%H:%MZ)"
  nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader | sed 's/^/card: /'
  echo "suveryn-core: $(git -C "$CORE" rev-parse --short HEAD) ($(git -C "$CORE" rev-parse --abbrev-ref HEAD))"
  echo "model: $(basename "$MODEL")"
  cat "$RESULTS/prompt-cache.txt"
  sed 's/^/control tokens, /' "$RESULTS/control-tokens.txt"
  for csv in "$RESULTS"/memory-*.csv; do   # this run's and any earlier run's kept in $WORK
    tag="$(basename "$csv" .csv)"; tag="${tag#memory-}"
    echo "llama.cpp $tag (${LLAMA_COMMIT[$tag]:0:7}): peak $(sort -n "$csv" | tail -1) MiB used"
  done
  [ "$MEANING" != 0 ] && [ -f "$RESULTS/meaning.txt" ] && cat "$RESULTS/meaning.txt"
  for set in WORDS SUMS; do
    is_on "$set" || continue
    cat "$RESULTS/${set,,}.txt"
    [ -f "$RESULTS/${set,,}-ref.txt" ] && sed "s/^/$COMPARE_REF: /" "$RESULTS/${set,,}-ref.txt"
  done
  for xml in "$RESULTS"/*.xml; do
    [ -f "$xml" ] && ! is_on ONLY_MEANING || continue
    name="$(basename "$xml" .xml)"
    uv run python - "$xml" "$name" "${RC[$name]:-?}" <<'PY'
import sys, xml.etree.ElementTree as ET
r = ET.parse(sys.argv[1]).getroot()
s = r if r.tag == "testsuite" else r.find("testsuite")
t, f, e, k = (int(s.get(a, 0)) for a in ("tests", "failures", "errors", "skipped"))
print(f"{sys.argv[2]}: {t - f - e - k} passed, {f} failed, {e} errors, {k} skipped (exit {sys.argv[3]})")
PY
  done
  for log in "$RESULTS"/reader-*.log; do
    [ -f "$log" ] || continue
    echo "out of memory in $(basename "$log"): $(grep -ci 'out of memory' "$log" || true)"
  done
  for j in "$RESULTS"/answers-*.json; do
    case "$j" in */answers-ref-*) continue;; esac  # COMPARE_REF's: compared below, by number and kind only
    [ -f "$j" ] && uv run python -c "import json,sys; r=json.load(open(sys.argv[1])); s=sorted(c['seconds'] for c in r['cases'] if 'seconds' in c); print(f\"{sys.argv[1].split('/')[-1]}: {r['passed']}/{r['total']} cases, median {s[len(s)//2] if s else '?'} s per answer\"); [print('  failed:', f) for f in r['failures']]" "$j"
  done
  if [ -n "$COMPARE_REF" ] && [ -n "${RC[answers-ref-$LLAMA_TAG]:-}" ]; then  # made in this round, never an earlier one's
    compared=0
    for j in "$RESULTS"/answers-ref-*.json; do  # beside the same model's report by the checkout's code
      here="$RESULTS/$(basename "$j" | sed 's/^answers-ref-/answers-/')"
      [ -f "$j" ] && [ -f "$here" ] || continue
      uv run python packages/rag/tests/answers_compare.py "$here" "$j" "$(git -C "$CORE" rev-parse --short HEAD)" "$COMPARE_REF"
      compared=1
    done
    [ "$compared" = 1 ] || echo "COMPARE_REF=$COMPARE_REF: no pair of reports to compare (exit ${RC[answers-$LLAMA_TAG]:-?} here," \
      "${RC[answers-ref-$LLAMA_TAG]} at the ref; see $RESULTS/answers-$LLAMA_TAG.log and answers-ref-$LLAMA_TAG.log, the" \
      "latter for you, not to paste)"
  fi
  # the planted-instruction set (suveryn-tracker#415): counts per model and per run (as asked, marked, each variant); never text
  if is_on PLANTED || is_on ONLY_PLANTED; then  # this round's only: an earlier round's report stays unread
    uv run python packages/rag/tests/planted_report.py "$RESULTS/planted-$LLAMA_TAG.json" "$RESULTS/planted-runs-$LLAMA_TAG.json"
  fi
  for j in "$RESULTS"/runs-*.json; do
    [ -f "$j" ] && uv run python -c "
import json, sys
for name, r in json.load(open(sys.argv[1])).items():
    failed = [k for k, ok in r['checks'].items() if not ok]
    print(f\"{name} ({sys.argv[1].split('/')[-1]}): {len(r['checks']) - len(failed)}/{len(r['checks'])} held, {r['found']} of {r['facts']} facts found, {r['seconds']} s\")
    score = ', '.join(f'{k} {a}/{b}' for k, (a, b) in (r.get('score') or {}).items() if b)
    if score:  # a run without expectations has none
        print('  score: ' + score)
    if r.get('in_part'):
        print('  read in part: ' + ', '.join(r['in_part']))
    [print('  failed:', f) for f in failed]" "$j"
  done
  for j in "$RESULTS"/people-*.json; do
    [ -f "$j" ] && uv run python -c "
import json, sys
r = json.load(open(sys.argv[1]))
print(f\"several people ({sys.argv[1].split('/')[-1]}), {r['playbook']} on {r['spec']}: seconds as median (worst)\")
for l in r['levels']:
    t = lambda k: f\"{l[k]['median']} ({l[k]['worst']})\" if l[k] else '-'
    print(f\"  {l['people']} people: documents read {t('documents')}, first words {t('first_words')}, whole answer {t('answer')}, \"
          f\"playbook {t('playbook')}; told to wait {l['told_to_wait']}, playbook refused as busy {l['runs_refused']}, \"
          f\"failed {len(l['failed'])}, peak {l['peak_mib']} MiB, {l['seconds']} s in all\")
    [print('    failed:', f) for f in l['failed']]" "$j"
  done
  [ -d "$RESULTS/facts" ] && echo "what was read in your own runs: $RESULTS/facts (for you; not to paste)"
  [ -d "$RESULTS/answers" ] && echo "the answers to your own questions: $RESULTS/answers (for you; not to paste)"
  [ -d "$RESULTS/answers-ref" ] && [ -n "${RC[answers-ref-$LLAMA_TAG]:-}" ] \
    && echo "and by the code at $COMPARE_REF: $RESULTS/answers-ref (for you; not to paste)"
  for j in "$RESULTS"/reads-*.json; do
    [ -f "$j" ] && uv run python -c "import json,sys; r=json.load(open(sys.argv[1])); print(f\"{sys.argv[1].split('/')[-1]}: {r['playbook']}, {r['retries']} retries, failures: {r['failures'] or 'none'}\")" "$j"
  done
  for j in "$RESULTS"/variants-*.json; do
    [ -f "$j" ] && uv run python -c "
import json, sys
r = json.load(open(sys.argv[1])); s = r['summary']
print(f\"{sys.argv[1].split('/')[-1]}: {r['playbook']}, {s['all_right']}/{s['reads']} agreements read right, {s['seconds']} s; \"
      + 'per fact ' + ', '.join(f'{k} {v}' for k, v in s['per_fact'].items()))
print(f\"  all right, of {s['reads'] // 2} each, by \" + '; '.join(f'{d}: ' + ', '.join(f'{f} {n}' for f, n in v.items()) for d, v in s['all_right_by'].items()))" "$j"
  done
} | tee "$RESULTS/summary.txt"
echo
echo "Paste everything between the lines above (from 'GPU round') back into the chat. Reports: $RESULTS"
