data "azurerm_client_config" "current" {}

resource "random_string" "unique" {
  length  = 6
  special = false
  upper   = false
}

locals {
  suffix       = random_string.unique.result
  prefix       = "sremcp${local.suffix}"
  foundry_name = "aif${local.prefix}"
  project_name = "fp${local.prefix}"
  app_name     = "sre-mcp-${local.suffix}"
  project_url  = "https://${local.foundry_name}.services.ai.azure.com/api/projects/${local.project_name}"
  tags         = { managed_by = "terraform", repo = "azure-sre-mcp" }
}

resource "azurerm_resource_group" "app" {
  name     = "rg-azure-sre-mcp-${local.suffix}-${lower(replace(var.location, " ", ""))}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_container_registry" "image" {
  name                = "acr${local.prefix}"
  resource_group_name = azurerm_resource_group.app.name
  location            = azurerm_resource_group.app.location
  sku                 = "Standard"
  admin_enabled       = false
  tags                = local.tags
}

resource "azurerm_log_analytics_workspace" "app" {
  name                = "log-${local.prefix}"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}

resource "azurerm_container_app_environment" "app" {
  name                       = "cae-${local.prefix}"
  location                   = azurerm_resource_group.app.location
  resource_group_name        = azurerm_resource_group.app.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.app.id
  tags                       = local.tags
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
}

resource "azurerm_user_assigned_identity" "app" {
  name                = "id-${local.prefix}-mcp"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  tags                = local.tags
}

resource "azurerm_role_assignment" "registry" {
  scope                = azurerm_container_registry.image.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_key_vault" "app" {
  name                          = "kv${local.prefix}"
  location                      = azurerm_resource_group.app.location
  resource_group_name           = azurerm_resource_group.app.name
  tenant_id                     = data.azurerm_client_config.current.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  public_network_access_enabled = false
  purge_protection_enabled      = true
  soft_delete_retention_days    = 7
  tags                          = local.tags
}

resource "azurerm_container_app" "app" {
  count                        = var.image_tag == "" ? 0 : 1
  name                         = local.app_name
  resource_group_name          = azurerm_resource_group.app.name
  container_app_environment_id = azurerm_container_app_environment.app.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }
  registry {
    server   = azurerm_container_registry.image.login_server
    identity = azurerm_user_assigned_identity.app.id
  }
  ingress {
    external_enabled = false
    target_port      = 8000
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 1
    max_replicas = 3
    container {
      name   = "mcp"
      image  = "${azurerm_container_registry.image.login_server}/azure-sre-mcp:${var.image_tag}"
      cpu    = 0.5
      memory = "1Gi"
      env {
        name  = "SRE_AGENT_ENDPOINT"
        value = azapi_resource.sre.output.properties.agentEndpoint
      }
      env {
        name  = "SRE_AGENT_NAME"
        value = azapi_resource.sre.name
      }
      env {
        name  = "MCP_TENANT_ID"
        value = data.azurerm_client_config.current.tenant_id
      }
      env {
        name  = "MCP_CLIENT_ID"
        value = azuread_application.mcp.client_id
      }
      env {
        name  = "MCP_MANAGED_IDENTITY_CLIENT_ID"
        value = azurerm_user_assigned_identity.app.client_id
      }
    }
  }
  lifecycle {
    ignore_changes = [ingress[0].external_enabled]
    precondition {
      condition     = length(var.allowed_client_ids) > 0
      error_message = "Set allowed_client_ids before deploying the public server."
    }
  }
  depends_on = [azurerm_role_assignment.registry, azuread_application_federated_identity_credential.mcp]
}

resource "azapi_resource" "auth" {
  count     = var.image_tag == "" ? 0 : 1
  type      = "Microsoft.App/containerApps/authConfigs@2025-01-01"
  name      = "current"
  parent_id = azurerm_container_app.app[0].id
  body = {
    properties = {
      platform         = { enabled = true }
      globalValidation = { unauthenticatedClientAction = "Return401" }
      httpSettings     = { requireHttps = true }
      identityProviders = {
        azureActiveDirectory = {
          enabled = true
          registration = {
            clientId     = azuread_application.mcp.client_id
            openIdIssuer = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
          }
          validation = {
            allowedAudiences           = ["api://${azuread_application.mcp.client_id}"]
            defaultAuthorizationPolicy = { allowedApplications = var.allowed_client_ids }
            jwtClaimChecks             = { allowedClientApplications = var.allowed_client_ids }
          }
        }
      }
    }
  }
}

resource "azapi_update_resource" "public_ingress" {
  count                  = var.image_tag == "" ? 0 : 1
  type                   = "Microsoft.App/containerApps@2025-01-01"
  resource_id            = azurerm_container_app.app[0].id
  response_export_values = ["properties.configuration.ingress.fqdn"]
  body = {
    properties = {
      configuration = {
        ingress = { external = true }
      }
    }
  }
  depends_on = [azapi_resource.auth]
}
