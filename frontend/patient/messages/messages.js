import { mountMessagesPage } from "../../shared/conversations.js";
import { $ } from "../../shared/dom-helpers.js";
import { startPage } from "../../shared/page-layout.js";

await startPage("PATIENT");

mountMessagesPage($("#messages"), { role: "PATIENT" });
