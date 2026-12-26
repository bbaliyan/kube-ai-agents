var app = WebApplication.CreateBuilder(args).Build(); app.MapGet("/", () => Shop.Core.Money.Add(1, 2)); app.Run();
