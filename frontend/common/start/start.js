import { session } from "/api/shared/client.js";
import { homeFor } from "../../shared/page-layout.js";

const principal = await session.check();
location.replace(principal ? homeFor(principal.role) : "/login");
