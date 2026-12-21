# Instructions
Read the [README](README.md) and [implementation requirements](implementation-requirements.md)

Any coding agent specific information or coding preferences should go into [implementation requirements](implementation-requirements.md) 

The [README](README.md) should just be information that the user needs to know to understand what the repo is and how to use it. It should keep things simple, clear, concise and understandable by a 5 year old without using analogies.

Make sure no secrets get committed to git and update .gitignore accordingly

# Style Guides
This repo should easily be redeployable with Infrastructure as Code (Terraform) and whenever possible use Terraform for deployment of resources. Use https://github.com/scallighan/maf-harness-workiq/tree/main/terraform as a style guide and also use TF_VAR_* in environment variables like https://github.com/scallighan/maf-harness-workiq/blob/main/terraform/env.sample for any variables.
