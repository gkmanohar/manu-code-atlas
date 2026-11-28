import React from "react";
import { formatPrice, add } from "@utils/format";
import Button from "./components/Button";
import { Cart } from "./cart";

export function mount(selector: string) {
  const cart = new Cart();
  cart.addItem(add(1, 2));
  return render(selector, <Button label={formatPrice(cart.total())} />);
}

function render(selector: string, node: unknown) {
  return { selector, node };
}
