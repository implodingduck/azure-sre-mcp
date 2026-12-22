output "resource_group_name" {
  value = azurerm_resource_group.app.name
}

output "registry_name" {
  value = azurerm_container_registry.image.name
}

output "mcp_url" {
  value = var.image_tag == "" ? null : "https://${azapi_update_resource.public_ingress[0].output.properties.configuration.ingress.fqdn}/mcp"
}

output "sample_workload_url" {
  value = var.sample_image_tag == "" ? null : "https://${azurerm_container_app.sample[0].ingress[0].fqdn}"
}

output "sample_workload_id" {
  value = var.sample_image_tag == "" ? null : azurerm_container_app.sample[0].id
}

output "mcp_client_id" {
  value = azuread_application.mcp.client_id
}

output "mcp_scope_id" {
  value = random_uuid.mcp_scope.result
}

output "sre_agent_id" {
  value = azapi_resource.sre.id
}

output "foundry_project_endpoint" {
  value = local.project_url
}

output "foundry_project_id" {
  value = azapi_resource.project.id
}

output "application_insights_id" {
  value = azurerm_application_insights.foundry.id
}

output "model_deployment" {
  value = azapi_resource.model.name
}

output "foundry_mcp_connection" {
  value = var.image_tag == "" ? null : azapi_resource.mcp_connection[0].name
}
