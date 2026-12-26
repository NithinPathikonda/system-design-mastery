# Object Storage and CDN

## In one minute
**Object storage** (such as Amazon S3) keeps files of any size cheaply and very safely, reached by key over HTTP. A **CDN** keeps copies close to users. Together they serve images, video and downloads, so your own servers never carry the bytes.

## How it works
| | Block storage | File storage | Object storage |
|---|---|---|---|
| Looks like | A disk | Shared folders | Key → bytes and metadata |
| Change part of a file | Yes | Yes | Usually replace the whole object |
| Fits | Databases | Shared tools | Media, backups, data lakes |

**Safe upload without your servers**
```mermaid
sequenceDiagram
    participant C as Client
    participant A as Your API
    participant S as Object storage
    participant W as Worker
    C->>A: I want to upload photo.jpg
    A-->>C: signed URL, valid 10 minutes
    C->>S: upload the bytes
    S->>W: event: object created
    W->>W: check, scan, resize
    W->>A: mark as ready
```
**Large files** go in parts: send parts in parallel, retry only the failed ones, then complete. In Amazon S3 a part is 5 MiB to 5 GiB (the last may be smaller), with [up to 10,000 parts](https://docs.aws.amazon.com/AmazonS3/latest/userguide/qfacts.html).

**Staying safe**: three full copies use 3× space. **Erasure coding** splits data into, for example, 10 data and 4 parity pieces: it survives any 4 losses with only 1.4× space, but reading after a loss needs more work.

**CDN**: the user reaches a nearby location. If it has the file, it answers; if not, it fetches it from your storage once and keeps it. The cache key is normally the URL plus chosen headers.

## Use cases
| Case | Design | Why |
|---|---|---|
| Website scripts and images | CDN, file name with a hash, one-year cache | A new version gets a new name, so nothing needs clearing |
| Private invoices | Signed URL for a few minutes | Permission is checked by your API first |
| Video | Short segments through a CDN | Millions watch the same files |
| Old logs | Move to a colder, cheaper class | Rarely read |

## When not to use it
- **Object storage as a database**: no queries by content and slow for tiny, constant changes.
- **CDN for personal pages** unless you control the cache key carefully.
- **CDN when each file is read once**: you would pay for an extra step.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Long cache time | Fast, fewer origin requests | Hard to correct unless names change |
| Cold storage class | Cheap to keep | Retrieval costs money and may take hours |
| Erasure coding | Less space | More processing and network to rebuild |

## What goes wrong
- **Private data cached for everyone**: a page with a user's name is stored publicly. Fix: `Cache-Control: private, no-store` on personal replies.
- **Database says ready but the file is missing**, or the reverse. Fix: status `pending` first, mark `ready` after the storage event, and clean up old pending items.
- **A new popular file causes many origin requests** at once. Fix: an origin shield, and one fetch per file.
- **Unfinished multipart uploads** keep costing money. Fix: a rule that removes them after some days.
- **Public bucket by mistake**. Fix: block public access and use signed URLs.

## Interview questions
1. **Why not store images in the database?** They make backups and memory use grow, and the database cannot serve them as cheaply. Store the key and metadata there.
2. **How do you update a cached file immediately?** Use a new name. Purging works too, but takes time and depends on the provider.
3. **How does a 5 GB upload survive a lost connection?** Multipart upload: ask which parts arrived and send the rest.
4. **How do you avoid storing the same file twice?** Name objects by a hash of their content, and keep a count of references. Check ownership, so knowing a hash does not give access.
5. **What does "eleven nines" of durability mean?** 99.999999999% per object per year: with 10 million objects, you would expect to lose one about every 10,000 years. It does not protect you from deleting it yourself, so use versioning.
6. **How do you serve paid video?** Check the subscription in your API, then give short-lived signed URLs or cookies that the CDN checks. Add DRM if required.
