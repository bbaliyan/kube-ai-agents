using System.Net; using System.Net.Sockets; using Shop.Core; using Xunit;
public class MoneyTest {
  [Fact] public async Task AddsOverLoopback() {
    var listener = new TcpListener(IPAddress.Loopback, 0); listener.Start();
    using var client = new TcpClient();
    await client.ConnectAsync(IPAddress.Loopback, ((IPEndPoint)listener.LocalEndpoint).Port);
    using var served = await listener.AcceptTcpClientAsync();
    Assert.Equal(3m, Money.Add(1, 2));
  }
}
