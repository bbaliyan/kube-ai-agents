package shop;

import java.util.stream.IntStream;

public final class Cart {
    private Cart() {}

    public static int total(int... prices) {
        return IntStream.of(prices).sum();
    }
}
