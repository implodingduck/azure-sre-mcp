variable "subscription_id" {
  description = "Subscription for the deployment."
  type        = string
}

variable "location" {
  description = "Region supporting both Azure SRE Agent and the Copilot harness."
  type        = string
  default     = "centralus"
}

variable "image_tag" {
  description = "Image tag in the new registry. Leave empty for the first apply."
  type        = string
  default     = ""
}

variable "sample_image_tag" {
  description = "Sample workload image tag. Leave empty to skip the sample."
  type        = string
  default     = ""
}

variable "chat_model" {
  description = "Foundry model supporting reasoning and tool calling."
  type        = string
  default     = "gpt-5.2"
}

variable "chat_model_version" {
  description = "Foundry model version."
  type        = string
  default     = "2025-12-11"
}

variable "chat_model_capacity" {
  description = "Model deployment capacity in thousands of tokens per minute."
  type        = number
  default     = 10
}

variable "allowed_client_ids" {
  description = "Client application IDs allowed to call the MCP API."
  type        = list(string)
  default     = []
}

variable "grant_admin_consent" {
  description = "Grant tenant-wide delegated SRE API consent to the MCP app."
  type        = bool
  default     = false
}
