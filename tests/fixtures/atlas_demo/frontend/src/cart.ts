import type { Priced } from "./types";
import { BaseCart } from "./baseCart";

export class Cart extends BaseCart implements Priced {
  addItem(price: number) {
    this.items.push(price);
    this.log("added");
  }

  total(): number {
    return this.items.reduce((s, x) => s + x, 0);
  }
}
