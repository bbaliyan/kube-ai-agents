using Newtonsoft.Json;
using System.Linq;

namespace Shop;

public static class Cart
{
    public static int Total(string prices) => JsonConvert.DeserializeObject<int[]>(prices)!.Sum();
}
