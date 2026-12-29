use anyhow::{bail, ensure, Context, Result};
use skifflet_client::Launch;

fn cpu(s: &str) -> Result<u16> {
    let (whole, fraction) = s.split_once('.').unwrap_or((s, ""));
    ensure!(
        matches!(whole, "0" | "1")
            && fraction.len() <= 3
            && fraction.bytes().all(|b| b.is_ascii_digit())
            && !s.ends_with('.'),
        "invalid CPU decimal"
    );
    Ok(whole.parse::<u16>()? * 1000 + format!("{fraction:0<3}").parse::<u16>()?)
}

// Options are parsed only before the image. Everything after it remains
// literal argv or the existing explicit request-key form.
pub fn parse(args: &mut Vec<String>) -> Result<Launch> {
    let mut options = Launch::default();
    if args.first().is_none_or(|arg| arg != "run") {
        return Ok(options);
    }
    let mut i = 1;
    let mut seen = std::collections::BTreeSet::new();
    while let Some(flag) = args.get(i).filter(|s| s.starts_with('-') && *s != "-it") {
        let (key, value) = if let Some(pair) = flag.split_once('=') {
            pair
        } else {
            i += 1;
            (
                flag.as_str(),
                args.get(i).context("missing option value")?.as_str(),
            )
        };
        match key {
            "--network" | "--name" | "-p" | "--publish" => {
                let field = match key {
                    "--network" => &mut options.network,
                    "--name" => &mut options.name,
                    _ => &mut options.publish,
                };
                ensure!(
                    field.replace(value.to_owned()).is_none(),
                    "duplicate network flag"
                );
            }
            "-e" | "--env" => options.env.push(value.into()),
            "--memory" | "--cpus" | "--pids-limit" => {
                ensure!(seen.insert(key), "duplicate resource flag");
                match key {
                    "--memory" => {
                        options.memory_mib = value
                            .strip_suffix(['m', 'M'])
                            .context("memory requires MiB suffix m")?
                            .parse()?
                    }
                    "--cpus" => options.cpu_millis = cpu(value)?,
                    _ => options.pids = value.parse()?,
                }
            }
            _ => bail!("unsupported run option"),
        }
        i += 1;
    }
    options.validate()?;
    args.drain(1..i);
    Ok(options)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn argv(s: &str) -> Vec<String> {
        s.split_whitespace().map(String::from).collect()
    }
    #[test]
    fn explicit_private_endpoints() {
        let mut args =
            argv("run --network=private --name api-2 -p 127.0.0.1:18080:8080 image --name arg");
        let opts = parse(&mut args).unwrap();
        assert_eq!(opts.target().unwrap(), Some(8080));
        assert_eq!(args, argv("run image --name arg"));
        for bad in [
            "--network host --name foo",
            "--name foo",
            "--network private",
            "-p 127.0.0.1:18080:8080",
            "--network private --name localhost",
            "--network private --name a.b",
            "--network private --name 127",
            "--network private --name a --name b",
        ] {
            assert!(parse(&mut argv(&format!("run {bad} image"))).is_err());
        }
        for bad in [
            "0.0.0.0:18080:8080",
            "127.0.0.1:18081:8080",
            "127.0.0.1:18080:80",
            "127.0.0.1:18080:8080/udp",
            "127.0.0.1:18080:+8080",
            "127.0.0.1:18080:65536",
            "127.0.0.1:18080:8080 -p 127.0.0.1:18080:8080",
        ] {
            assert!(parse(&mut argv(&format!(
                "run --network private --name api --publish={bad} image"
            )))
            .is_err());
        }
    }
    #[test]
    fn options_stop_at_image() {
        let mut args = argv(
            "run -e A=a=b --memory=160m --cpus 0.375 --pids-limit 48 image echo --memory=500m",
        );
        let o = parse(&mut args).unwrap();
        assert_eq!(o.env, ["A=a=b"]);
        assert_eq!((o.memory_mib, o.cpu_millis, o.pids), (160, 375, 48));
        assert_eq!(args, argv("run image echo --memory=500m"));
        for s in [
            "run --cpus NaN img",
            "run --cpus 0.0001 img",
            "run --memory 5g img",
            "run --memory 64m --memory 64m img",
            "run -e PATH=/tmp img",
            "run -e HOST img",
        ] {
            assert!(parse(&mut argv(s)).is_err());
        }
    }
}
