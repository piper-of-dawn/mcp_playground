# Example Prompts

## Deep Impact Research

```text
Look at /home/karma/ats_python and compare HEAD to 458a95c.

Do a deep impact analysis of the changes.

First decide which available tools can help. Then:
1. Identify changed Python files and changed functions/classes.
2. For changed Python symbols, inspect static caller chains to understand what may call them.
3. Compare the refs to summarize changed commits, authors, and files.
4. Inspect structured diffs for the most important changed files.
5. Use source context or symbol lookup when a changed function/class needs explanation.

Write the result in Markdown.
Group findings by major behavior area.
For each area include:

## CHANGE HEADER
### INTENT
### FILES MODIFIED
### CALLER / DEPENDENCY IMPACT
### USER OR SYSTEM IMPACT
### RISKS / WHAT TO CHECK

Keep it casual and simple, but be specific about why the change matters.
```

## Shorter Version

```text
Look at /home/karma/ats_python and compare HEAD to 458a95c.
Deeply research the impact of the changes using changed Python symbols, caller chains, structured diffs, and source context.
Explain the likely behavior impact in Markdown with clear sections.
```

## Latest Commit Only

```text
Look at /home/karma/ats_python and analyze the impact of the latest commit.
Use get_changed_python_symbols first, then get_static_caller_chains for the changed symbols, then inspect the relevant diffs.
Explain what changed, what calls the changed code, and what could break.
```
