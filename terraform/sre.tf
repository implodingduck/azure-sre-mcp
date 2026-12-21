resource "azurerm_user_assigned_identity" "sre" {
  name                = "id-${local.prefix}-sre"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  tags                = local.tags
}

resource "azurerm_role_assignment" "sre_reader" {
  scope                = azurerm_resource_group.app.id
  role_definition_name = "Reader"
  principal_id         = azurerm_user_assigned_identity.sre.principal_id
}

resource "azapi_resource" "sre" {
  type      = "Microsoft.App/agents@2026-01-01"
  name      = "sre-${local.prefix}"
  parent_id = azurerm_resource_group.app.id
  location  = azurerm_resource_group.app.location
  tags      = local.tags
  body = {
    identity = {
      type                   = "UserAssigned"
      userAssignedIdentities = { (azurerm_user_assigned_identity.sre.id) = {} }
    }
    properties = {
      actionConfiguration = {
        identity    = azurerm_user_assigned_identity.sre.id
        accessLevel = "Low"
        mode        = "Review"
      }
      knowledgeGraphConfiguration = {
        identity         = azurerm_user_assigned_identity.sre.id
        managedResources = [azurerm_resource_group.app.id]
      }
      upgradeChannel = "Stable"
    }
  }
  response_export_values = ["properties.agentEndpoint"]
  depends_on             = [azurerm_role_assignment.sre_reader]
}

resource "azurerm_role_assignment" "sre_admin" {
  scope                = azapi_resource.sre.id
  role_definition_name = "SRE Agent Administrator"
  principal_id         = data.azurerm_client_config.current.object_id
}
