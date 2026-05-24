// main.bicep — Azure resources for the IT Support Copilot
//
// Provisions:
//   - Azure OpenAI account + GPT-4o-mini deployment       (the model)
//   - Container Apps Environment + Container App          (FastAPI host)
//   - User-assigned managed identity                       (Graph + Azure OpenAI access)
//   - Azure Bot Service (Channels Registration)           (Teams channel)
//   - Application Insights                                (observability)
//
// This is a deployment sketch — sized for a low-volume internal pilot.
// Production hardening (private endpoints, AOI content filters, customer-managed
// keys, regional failover) is left as comments where each would land.
//
// Deploy:
//   az deployment sub create --location eastus --template-file main.bicep \
//     --parameters @main.parameters.json

targetScope = 'subscription'

@description('Resource group name')
param rgName string = 'rg-it-copilot'

@description('Azure region')
param location string = 'eastus'

@description('Short app id used in resource names — lowercase, no spaces')
param appId string = 'itcopilot'

@description('Container image for the FastAPI server')
param containerImage string = 'ghcr.io/iambrucedavis/it-support-copilot:latest'

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: rgName
  location: location
}

module core 'modules/core.bicep' = {
  name: 'core'
  scope: rg
  params: {
    appId: appId
    location: location
    containerImage: containerImage
  }
}

output botId string = core.outputs.botId
output containerAppFqdn string = core.outputs.containerAppFqdn
