import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
  name: "WorkflowEndpoints.MenuButton",
  actionBarButtons: [
    {
      icon: "icon-[lucide--plug]",
      label: "Endpoints",
      tooltip: "Open Workflow Endpoints",
      onClick: () => window.open(api.fileURL("/workflow-endpoints/"), "_blank"),
    },
  ],
});
