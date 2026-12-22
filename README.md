# Azure SRE Agent MCP server

This server connects other agents to an existing Azure SRE Agent. It can start
conversations, send messages, read threads and messages, and list approvals.
Replies can take time. Read the thread and messages to check progress.

## Deploy the server

Install Azure CLI, Terraform and [uv](https://docs.astral.sh/uv/). Sign in with
`az login`. You need permission to create Azure resources, role assignments,
and an Entra application.

1. Copy `terraform/env.sample` to `terraform/.env`, fill in the subscription,
   and run:

   ```sh
   set -a; source terraform/.env; set +a
   terraform -chdir=terraform init
   terraform -chdir=terraform apply
   ```

2. Build the image in the new registry:

   ```sh
   az acr build --registry "$(terraform -chdir=terraform output -raw registry_name)" --image azure-sre-mcp:v1 .
   ```

3. Create the Foundry agent as described below. Put the client IDs of allowed
   calling apps, including the Foundry agent identity, in
   `TF_VAR_allowed_client_ids` as a JSON list. Set `TF_VAR_image_tag=v1`, then
   run `terraform -chdir=terraform apply`. This creates the server and the
   Foundry MCP connection. The MCP URL is available through
   `terraform -chdir=terraform output -raw mcp_url`.

Terraform creates a resource group, SRE Agent, Foundry project and model,
Application Insights, registry, Key Vault, Container Apps environment, and
Entra app registration. Foundry sends agent traces to Application Insights
using its project identity. Traces can include prompts and tool results; logs
are retained for 30 days.
The SRE Agent initially has Reader access only to the new resource group.
Grant it access to other resources separately. Each caller also needs an SRE
Agent role. An administrator must grant the MCP app consent for the SRE Agent
`Threads.ReadWrite.All` delegated permission; setting
`TF_VAR_grant_admin_consent=true` manages tenant-wide consent with Terraform.
If consent was granted separately, leave that setting false unless the existing
grant is imported into Terraform.
Role assignment propagation can delay deployment; retry if needed.

Keep Terraform state private, use encrypted remote state for shared deployments,
and never commit it. The Key Vault has public access disabled.
The container identity pulls the image and authenticates the MCP app through
federation; it is not granted SRE Agent access. Container Apps validates Entra
tokens before public ingress is enabled. Each request exchanges the caller's
delegated token for an SRE Agent token. Do not expose the container directly
without the authentication proxy. Only signed-in users are supported, not
app-only tokens.

The SRE Agent itself may use its own identity when taking actions in Azure.
Messages can trigger actions according to the agent's configuration. The server
does not automatically approve actions or wait for investigations to finish.
List operations return the API response without following pagination.

## Create a Foundry Copilot harness agent

The first Terraform apply creates the [Foundry project and model](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/use-tools-skills-copilot-harness).
Set these environment variables:

```sh
export FOUNDRY_PROJECT_ENDPOINT="$(terraform -chdir=terraform output -raw foundry_project_endpoint)"
export FOUNDRY_AGENT_NAME="sre-copilot"
export FOUNDRY_MODEL="$(terraform -chdir=terraform output -raw model_deployment)"
```

1. Create a **new** harness agent and its blueprint:

   ```sh
   uv run --extra foundry python scripts/create_foundry_agent.py bootstrap
   ```

2. Enable its Agent Blueprint endpoint and declare the MCP permission:

   ```sh
   export MCP_CLIENT_ID="$(terraform -chdir=terraform output -raw mcp_client_id)"
   export MCP_SCOPE_ID="$(terraform -chdir=terraform output -raw mcp_scope_id)"
   uv run --extra foundry python scripts/create_foundry_agent.py configure
   ```

   This preserves existing endpoint schemes. It replaces the blueprint's
   permission declaration for this MCP app with its `access_as_user` scope.

3. Add the agent identity client ID printed by `configure` to
   `TF_VAR_allowed_client_ids`, set `TF_VAR_image_tag=v1`, and apply Terraform
   as shown above.
4. Attach the Terraform-created connection:

   ```sh
   export MCP_SERVER_URL="$(terraform -chdir=terraform output -raw mcp_url)"
   export FOUNDRY_MCP_CONNECTION="$(terraform -chdir=terraform output -raw foundry_mcp_connection)"
   uv run --extra foundry python scripts/create_foundry_agent.py attach
   ```

5. Authorize your client to request the blueprint's `access_agent` scope and
   complete consent for the agent to access the MCP app. Follow the
   [endpoint authorization](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/configure-agent-endpoint-authorization#configure-agent-blueprint-access-preview)
   and [downstream consent](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/configure-user-delegation#complete-downstream-consent)
   instructions. Invoke the agent with a signed-in user's blueprint token.
   Use a new conversation and confirm an MCP call in the trace. Starting a
   thread or sending a message requires approval; read-only tools do not.

Foundry user delegation and SRE Agent APIs are preview features. The two
on-behalf-of exchanges and consent require verification in your tenant.

The `wait_for_investigation` tool checks for a reply or a request for approval
or authorization. Give it the thread ID and the user's message ID. For a new
thread, use `startMessage.id` from the create response. If the result is
`in_progress`, call it again. If it reports authorization or approval is
needed, open the thread in Azure SRE Agent and review the request there.
The tool never grants permissions or approves actions.

## Sample workload

The optional sample Container App has a healthy endpoint and an endpoint that
returns a simulated error. It contains no real data and is publicly reachable.

```sh
az acr build --registry "$(terraform -chdir=terraform output -raw registry_name)" \
  --image sre-sample:v1 --file examples/sample-workload/Dockerfile examples/sample-workload
export TF_VAR_sample_image_tag=v1
terraform -chdir=terraform apply
curl "$(terraform -chdir=terraform output -raw sample_workload_url)/health"
curl "$(terraform -chdir=terraform output -raw sample_workload_url)/fail"
```

Ask the SRE Agent to investigate errors in the resource shown by
`terraform -chdir=terraform output -raw sample_workload_id`. The `/fail`
endpoint creates an error log each time it is called. Keep the image tag in
`terraform/.env` for future applies.

## Local stdio server

For local use, set `SRE_AGENT_ENDPOINT` and `SRE_AGENT_NAME`, sign in with
`az login`, then configure your MCP client to run:

```json
{
  "mcpServers": {
    "azure-sre": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/azure-sre-mcp", "azure-sre-mcp"],
      "env": {
        "SRE_AGENT_ENDPOINT": "https://agent.example.region.azuresre.ai",
        "SRE_AGENT_NAME": "my-sre-agent"
      }
    }
  }
}
```

Local stdio uses Azure DefaultAzureCredential. Optional `SRE_USER_ID` and
`SRE_USER_DISPLAY_NAME` label messages but do not change the Azure identity.

Run tests with `uv run --extra dev --extra foundry pytest`.
