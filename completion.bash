# Tab completion for ./platform.sh in bash. Add this to ~/.bashrc: source <path to this folder>/completion.bash
# The commands come from `./platform.sh help`, so a new command there completes too.
_platform_sh() {
  local words=""
  case $COMP_CWORD in
    1) words="help $("$1" help 2>/dev/null | sed -n 's/^  \([a-z][a-z-]*\) .*/\1/p')" ;;
    2) if [ "${COMP_WORDS[1]}" = up ]; then words="--revision"; fi ;;
  esac
  # shellcheck disable=SC2207  # plain words, no spaces or globs
  COMPREPLY=($(compgen -W "$words" -- "${COMP_WORDS[COMP_CWORD]}"))
}
complete -F _platform_sh platform.sh
