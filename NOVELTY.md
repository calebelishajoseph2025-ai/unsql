# What UNSQL brings together

UNSQL gives database operators one workflow for asking a question, inspecting
the SQL, reviewing an action, and checking the result. The language model
proposes SQL. The execution core checks the proposal against the active dialect,
schema, policy, and approval requirements.

| Design choice | What an operator can observe |
| --- | --- |
| Explicit Plan and Build modes | The composer shows the workflow mode and the status bar shows the connection's effective access. |
| Approvals tied to a proposed step | The terminal displays the statement, targets, and risk. The core checks the approval against the step it authorized. Destructive actions can require typed confirmation. |
| Separate execution and verification | The query workspace shows execution results. The audit stream records decisions and observed outcomes where the engine supports them. |
| A shared local core | The Go TUI, headless CLI, and MCP server use the Python execution layer. The TUI uses local stdio. |
| Engine-specific capability reporting | Transaction, rollback, and observation limits differ across database engines. The selected engine determines what UNSQL can report and verify. |

See the [quick start](README.md#quick-start) for the operator workflow.
