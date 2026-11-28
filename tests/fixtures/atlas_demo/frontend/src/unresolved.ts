import { ghost } from "./missing";
import leftPad from "left-pad";

export async function lazy(name: string) {
  const mod = await import("./utils/math");
  const other = await import(name);
  return [ghost, leftPad, mod, other];
}
