source "https://rubygems.org"

# Jekyll
gem "jekyll", "~> 4.3.3"
gem "csv", "~> 3.3.6"
gem "base64", "~> 0.3.0"
gem "bigdecimal", "~> 3.1"

# Theme
gem "jekyll-theme-minimal", "~> 0.2.0"

# GitHub Pages (optional, for testing locally with the same setup as GitHub Pages)
# Uncomment the line below if you want to use github-pages gem
# gem "github-pages", group: :jekyll_plugins

# Plugins
group :jekyll_plugins do
  gem "jekyll-feed", "~> 0.12"
  gem "jekyll-seo-tag", "~> 2.8"
  gem "jekyll-sitemap", "~> 1.4"
end

# Windows and JRuby does not include zoneinfo files, so bundle the tzinfo-data gem
# and associated library.
platforms :mingw, :x64_mingw, :mswin, :jruby do
  gem "tzinfo", ">= 1", "< 3"
  gem "tzinfo-data"
end

# Performance-booster for watching directories on Windows
gem "wdm", "~> 0.1", :platforms => [:mingw, :x64_mingw, :mswin]

# Lock `http_parser.rb` gem to `v0.6.x` on JRuby builds since newer versions of the gem
# do not have a Java counterpart.
gem "http_parser.rb", "~> 0.6.0", :platforms => [:jruby]
