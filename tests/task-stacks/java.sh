# shellcheck shell=sh disable=SC2034
set -e
# The test of the stack java, for run.sh. fill and build run in the image, in the sample project.
format=maven
# The least number of requests that get a package or its versions.
packages=100
# The paths that a client asks for without a login first. The Maven wrapper is a client of its own.
login_after_401='/apache-maven-[0-9.]+-bin[.]tar[.]gz$'
refused_requests='GET 
GET org/
GET org/junit
GET org/junit/jupiter/junit-jupiter/6.0.1
GET org/junit/jupiter/junit-jupiter/6.0.1/
GET org/junit/jupiter/junit-jupiter/6.0.1/junit-jupiter-6.0.1.pom?a=b
GET org/../../../npm/task-npm/ms/ms-1.tgz
PUT org/junit/jupiter/junit-jupiter/6.0.1/junit-jupiter-6.0.1.pom
DELETE org/junit/jupiter/junit-jupiter/6.0.1/junit-jupiter-6.0.1.pom'
wrapper=org.apache.maven.plugins:maven-wrapper-plugin:3.3.4:wrapper

fill() {
  mvn -B -ntp verify
  mvn -B -ntp "$wrapper"
  maven=org/apache/maven/apache-maven/3.10.3
  mkdir -p "$HOME/.m2/repository/$maven"
  curl -fsS -o "$HOME/.m2/repository/$maven/apache-maven-3.10.3-bin.tar.gz" "https://repo.maven.apache.org/maven2/$maven/apache-maven-3.10.3-bin.tar.gz"
  cd "$HOME/.m2/repository"
  find . -name '*.pom' -o -name '*.jar' -o -name '*.tar.gz' -o -name '*.zip' | sed "s|^\./\(.*\)|upload-file = \"\1\"\nurl = \"$STORE/\1\"|" >/tmp/uploads
  curl -fsS -u "$LOGIN" --parallel --parallel-max 8 -K /tmp/uploads
}

build() {
  mvn -B -ntp verify
  header="Authorization: placeholder"
  # A version range and an update need the metadata, and another server than Artifact Keeper needs the checksum files.
  for file in maven-metadata.xml maven-metadata.xml.sha1 6.0.1/junit-jupiter-6.0.1.pom.sha1; do
    curl -fsS -o /dev/null -H "$header" "${TASK_PACKAGE_URLS}org/junit/jupiter/junit-jupiter/$file"
  done
  # The Maven of the wrapper of a project.
  mvn -B -ntp "$wrapper"
  ./mvnw -B -ntp --offline verify
}
