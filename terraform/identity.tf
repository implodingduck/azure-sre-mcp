data "azuread_service_principal" "sre" {
  client_id = "59f0a04a-b322-4310-adc9-39ac41e9631e"
}

resource "random_uuid" "mcp_scope" {}

resource "azuread_application" "mcp" {
  display_name     = "azure-sre-mcp-${local.suffix}"
  sign_in_audience = "AzureADMyOrg"
  owners           = [data.azurerm_client_config.current.object_id]

  api {
    requested_access_token_version = 2
    oauth2_permission_scope {
      admin_consent_description  = "Allow the application to use Azure SRE MCP as the signed-in user."
      admin_consent_display_name = "Access Azure SRE MCP"
      user_consent_description   = "Allow the application to use Azure SRE MCP on your behalf."
      user_consent_display_name  = "Access Azure SRE MCP"
      enabled                    = true
      id                         = random_uuid.mcp_scope.result
      type                       = "User"
      value                      = "access_as_user"
    }
  }
  required_resource_access {
    resource_app_id = data.azuread_service_principal.sre.client_id
    resource_access {
      id   = data.azuread_service_principal.sre.oauth2_permission_scope_ids["Threads.ReadWrite.All"]
      type = "Scope"
    }
  }
  lifecycle {
    ignore_changes = [identifier_uris]
  }
}

resource "azuread_application_identifier_uri" "mcp" {
  application_id = azuread_application.mcp.id
  identifier_uri = "api://${azuread_application.mcp.client_id}"
}

resource "azuread_service_principal" "mcp" {
  client_id = azuread_application.mcp.client_id
  owners    = [data.azurerm_client_config.current.object_id]
}

resource "azuread_application_federated_identity_credential" "mcp" {
  application_id = azuread_application.mcp.id
  display_name   = "container-app-identity"
  audiences      = ["api://AzureADTokenExchange"]
  issuer         = "https://login.microsoftonline.com/${data.azurerm_client_config.current.tenant_id}/v2.0"
  subject        = azurerm_user_assigned_identity.app.principal_id
}

resource "azuread_service_principal_delegated_permission_grant" "sre" {
  count                                = var.grant_admin_consent ? 1 : 0
  service_principal_object_id          = azuread_service_principal.mcp.object_id
  resource_service_principal_object_id = data.azuread_service_principal.sre.object_id
  claim_values                         = ["Threads.ReadWrite.All"]
}
