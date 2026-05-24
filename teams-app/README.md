# Teams app package

Sideload-ready Teams app manifest. Pair it with the FastAPI server in `copilot_agent/server.py` and an Azure Bot Service registration.

## Required for sideload

1. Add `color.png` (192×192) and `outline.png` (32×32, transparent) to this directory.
2. Replace `REPLACE_WITH_AZURE_BOT_APP_ID` in `manifest.json` with the Bot Service app id.
3. Replace `your-tenant.azurewebsites.net` in `validDomains` with the actual hostname of the deployed server.
4. Zip this directory: `cd teams-app && zip -r ../it-support-copilot.zip .`
5. In Teams → Apps → Upload a custom app → select the zip.

The Teams admin needs `Permission for users to upload custom apps` enabled in the Teams admin centre.

## What's missing here

This manifest references icons that aren't committed (the portfolio repo doesn't ship binary assets). For a real deployment, add the two PNGs and update the `botId` placeholder. The Bicep scripts in `../deploy/bicep/` provision the Bot Service registration that produces the `botId`.
