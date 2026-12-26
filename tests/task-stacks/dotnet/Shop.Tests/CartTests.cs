using Shop;
using Xunit;

public class CartTests
{
    [Fact]
    public void AddsThePrices() => Assert.Equal(3, Cart.Total("[1, 2]"));
}
