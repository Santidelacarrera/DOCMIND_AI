import { fixtures as base } from "./base.mjs";
import { fixtures as own } from "./propias.mjs";
export const fixtures = (path, q, method) => own(path, q, method) ?? base(path, q, method);
