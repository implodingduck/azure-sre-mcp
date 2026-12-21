resource "azapi_resource" "foundry" {
  type                      = "Microsoft.CognitiveServices/accounts@2026-05-01"
  name                      = local.foundry_name
  parent_id                 = azurerm_resource_group.app.id
  location                  = azurerm_resource_group.app.location
  schema_validation_enabled = false
  tags                      = local.tags
  body = {
    kind     = "AIServices"
    sku      = { name = "S0" }
    identity = { type = "SystemAssigned" }
    properties = {
      disableLocalAuth       = true
      allowProjectManagement = true
      customSubDomainName    = local.foundry_name
      publicNetworkAccess    = "Enabled"
      networkAcls            = { defaultAction = "Allow" }
    }
  }
}

resource "azapi_resource" "project" {
  type                      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name                      = local.project_name
  parent_id                 = azapi_resource.foundry.id
  location                  = azurerm_resource_group.app.location
  schema_validation_enabled = false
  response_export_values    = ["identity.principalId"]
  body = {
    sku      = { name = "S0" }
    identity = { type = "SystemAssigned" }
    properties = {
      displayName = "Azure SRE MCP"
      description = "Copilot harness agent connected to Azure SRE Agent."
    }
  }
}

resource "azurerm_application_insights" "foundry" {
  name                         = "appi-${local.prefix}"
  resource_group_name          = azurerm_resource_group.app.name
  location                     = azurerm_resource_group.app.location
  application_type             = "web"
  workspace_id                 = azurerm_log_analytics_workspace.app.id
  local_authentication_enabled = false
  retention_in_days            = 30
  tags                         = local.tags
}

resource "azurerm_role_assignment" "foundry_traces_ingest" {
  scope                = azurerm_application_insights.foundry.id
  role_definition_name = "Monitoring Metrics Publisher"
  principal_id         = azapi_resource.project.output.identity.principalId
}

resource "azurerm_role_assignment" "foundry_traces_reader" {
  scope                = azurerm_application_insights.foundry.id
  role_definition_name = "Log Analytics Reader"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azapi_resource" "foundry_traces" {
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name                      = "application-insights"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  body = {
    properties = {
      category      = "AppInsights"
      target        = azurerm_application_insights.foundry.id
      authType      = "ProjectManagedIdentity"
      isSharedToAll = false
      metadata = {
        ApiType                             = "Azure"
        ResourceId                          = azurerm_application_insights.foundry.id
        ApplicationInsightsConnectionString = azurerm_application_insights.foundry.connection_string
      }
    }
  }
  depends_on = [azurerm_role_assignment.foundry_traces_ingest]
}

resource "azapi_resource" "model" {
  type                      = "Microsoft.CognitiveServices/accounts/deployments@2024-10-01"
  name                      = var.chat_model
  parent_id                 = azapi_resource.foundry.id
  schema_validation_enabled = false
  body = {
    sku = {
      name     = "GlobalStandard"
      capacity = var.chat_model_capacity
    }
    properties = {
      model = {
        format  = "OpenAI"
        name    = var.chat_model
        version = var.chat_model_version
      }
    }
  }
  depends_on = [azapi_resource.project]
}

resource "azurerm_role_assignment" "foundry_user" {
  scope                = azapi_resource.project.id
  role_definition_name = "Foundry User"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_role_assignment" "foundry_project_manager" {
  scope                = azapi_resource.project.id
  role_definition_name = "Foundry Project Manager"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azapi_resource" "mcp_connection" {
  count                     = var.image_tag == "" ? 0 : 1
  type                      = "Microsoft.CognitiveServices/accounts/projects/connections@2025-06-01"
  name                      = "azure-sre-mcp"
  parent_id                 = azapi_resource.project.id
  schema_validation_enabled = false
  body = {
    properties = {
      category      = "RemoteTool"
      target        = "https://${azapi_update_resource.public_ingress[0].output.properties.configuration.ingress.fqdn}/mcp"
      authType      = "AgentOnBehalfOfUser"
      scopes        = ["api://${azuread_application.mcp.client_id}/access_as_user"]
      metadata      = { type = "generic_mcp" }
      isSharedToAll = false
    }
  }
}
