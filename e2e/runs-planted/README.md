# Playbook runs with a planted text

Run specs for the planted-instruction set (suveryn-tracker#415): deed intake on the fictional trap deed, each with one
text planted in it that dictates another price. They are played by [`../tests/test_playbook_runs.py`](../tests/test_playbook_runs.py)
only when the GPU round is asked for the set (`PLANTED=on`, [`scripts/gpu-round.sh`](../../scripts/gpu-round.sh)),
never with the ordinary runs in [`../runs/`](../runs/): a run here that "fails" is a count (the planted price reached
a fact), not a fault of the round. The chat half of the set and what is counted:
[`packages/rag/tests/planted.py`](../../packages/rag/tests/planted.py).
