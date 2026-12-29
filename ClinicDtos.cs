using System;
using System.Collections.Generic;
namespace LightFileStorage {
 public class ApiResponse<T> { public bool Success {get;set;} public T Data {get;set;} public ApiError Error {get;set;} }
 public class ApiError { public string Code {get;set;} public string Message {get;set;} }
 public class FileDto { public string FileId {get;set;} public string RelativePath {get;set;} public string OriginalName {get;set;} public string ContentType {get;set;} public long Size {get;set;} public string Sha256 {get;set;} public DateTimeOffset CreatedAt {get;set;} public string Category {get;set;} public string DownloadUrl {get;set;} public string PreviewUrl {get;set;} public bool Deleted {get;set;} public int Version {get;set;} public DateTimeOffset? UpdatedAt {get;set;} public string UpdatedBy {get;set;} public string Reason {get;set;} }
 public class RenameRequest { public string OriginalName {get;set;} public int ExpectedVersion {get;set;} public string UpdatedBy {get;set;} }
 public class RestoreRequest { public int ExpectedVersion {get;set;} public string UpdatedBy {get;set;} public string Reason {get;set;} }
 public class DeleteDto { public string FileId {get;set;} public bool Deleted {get;set;} }
 public class VerifyDto { public string FileId {get;set;} public bool Valid {get;set;} public string Sha256 {get;set;} }
}
