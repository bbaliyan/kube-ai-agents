# GitLab runs this file with its own seeds, on the first start only. So the token of the test needs no second Rails boot.
token = User.admins.first.personal_access_tokens.build(
  name: 'test', scopes: %w[api sudo], expires_at: 2.days.from_now, organization: Organizations::Organization.first
)
token.set_token(ENV.fetch('TEST_ADMIN_TOKEN'))
token.save!
