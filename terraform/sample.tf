resource "azurerm_user_assigned_identity" "sample" {
  count               = var.sample_image_tag == "" ? 0 : 1
  name                = "id-${local.prefix}-sample"
  location            = azurerm_resource_group.app.location
  resource_group_name = azurerm_resource_group.app.name
  tags                = local.tags
}

resource "azurerm_role_assignment" "sample_registry" {
  count                = var.sample_image_tag == "" ? 0 : 1
  scope                = azurerm_container_registry.image.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.sample[0].principal_id
}

resource "azurerm_container_app" "sample" {
  count                        = var.sample_image_tag == "" ? 0 : 1
  name                         = "sre-sample-${local.suffix}"
  resource_group_name          = azurerm_resource_group.app.name
  container_app_environment_id = azurerm_container_app_environment.app.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.sample[0].id]
  }
  registry {
    server   = azurerm_container_registry.image.login_server
    identity = azurerm_user_assigned_identity.sample[0].id
  }
  ingress {
    external_enabled = true
    target_port      = 8000
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 1
    max_replicas = 1
    container {
      name   = "sample"
      image  = "${azurerm_container_registry.image.login_server}/sre-sample:${var.sample_image_tag}"
      cpu    = 0.25
      memory = "0.5Gi"

      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }
      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/health"
      }
    }
  }
  depends_on = [azurerm_role_assignment.sample_registry]
}
