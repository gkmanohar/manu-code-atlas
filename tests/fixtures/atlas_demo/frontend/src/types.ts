export interface Priced {
  total(): number;
}

export interface Discounted extends Priced {
  discount: number;
}
