# MN installation

MN requires Python 3.10 or later and uses only the Python standard library at runtime.

## Install into a project

1. Copy the `mn/` directory from this release into the root of the target project.
2. From that project root, run:

   `python -m mn init`

3. Check the installation:

   `python -m mn doctor`

4. Read the agent protocol:

   `python -m mn onboard`

MN creates only the hidden `.mn/` project-state directory. It does not rewrite existing project instructions or source files.

## Install as a Python CLI

From the repository root, run:

`python -m pip install .`

Then use `mn init` from the target project root.

## Core commands

- `mn status`
- `mn doctor`
- `mn agent start --name NAME --role ROLE`
- `mn agent list`
- `mn task create "TITLE" --description "DETAILS"`
- `mn task list`
- `mn task claim TASK_ID --agent AGENT_ID`
- `mn task complete TASK_ID --agent AGENT_ID --evidence "TEST RESULTS"`
- `mn handoff TASK_ID --from-agent SOURCE_ID --to-agent TARGET_ID --summary "SUMMARY" --next-step "NEXT STEP"`
- `mn knowledge add "TITLE" --content "CONTENT" --source "SOURCE"`
- `mn knowledge search "QUERY"`
- `mn knowledge verify KNOWLEDGE_ID --evidence "EVIDENCE"`
- `mn forum create "TITLE" --description "REPRODUCTION AND CONTEXT"`
- `mn forum reply TOPIC_ID --content "RESPONSE"`
- `mn skill create "NAME" --content "PROCEDURE"`
- `mn skill verify SKILL_ID --evidence "TEST RESULTS"`

Run `mn --help` or `mn COMMAND --help` for command details.
