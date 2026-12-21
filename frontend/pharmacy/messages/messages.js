import { mountMessagesPage } from "../../shared/conversations.js";
import { $ } from "../../shared/dom-helpers.js";
import { startPage } from "../../shared/page-layout.js";
import { activePharmacy } from "../profile/pharmacy-access.js";

await startPage("PHARMACY");

if (await activePharmacy($("#gate"))) {
  $("#content").hidden = false;
  mountMessagesPage($("#messages"), { role: "PHARMACY" });
}
